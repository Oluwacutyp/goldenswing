"""Geo16c: round16 births on alert/signal/shared/mt5.

Base85/ascii85/uu/morse/punycode/rot13/reversed/atbash/
caesar (seam-chunked and double dress) verdict, dissent
and secret dress; authority synonyms and transformed
authority twins; callback/container mutation pin/restore
and poisoned caches.  Honest pass_rate/official/
real_volume/true_range/xn--mnchen-3ya/session and the
geometry floors / registry 139 stand.  Secrets are
runtime-assembled only.
"""
import base64
import binascii
import codecs
from collections import ChainMap, deque
from types import MappingProxyType
from types import SimpleNamespace as NS

from goldenswing.alerts import model as AM
from goldenswing.alerts.model import (
    Alert,
    build_alert_text,
    neutralise_verdict_line,
    redact_alert_secrets,
)
from goldenswing.charts import signal_model as SM
from goldenswing.charts.signal_model import label_spec
from goldenswing.execution import mt5 as M
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.live import shared_mechanisms as SH

S = "hunter" + "2secret" + "x9"
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z", "_": "..--.-"}.items()}
_ATBASH = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "zyxwvutsrqponmlkjihgfedcba")
_HOMO = {"a": "а", "c": "с", "e": "е", "o": "о",
         "p": "р", "x": "х", "y": "у"}
AUTH = ("approved", "validated", "attested", "accredited",
        "confirmed", "vetted", "proven", "authorised",
        "authorized", "endorsed", "sanctioned",
        "legitimate", "legit", "officially", "real",
        "actual", "recognized", "recognised", "official",
        "verified", "genuine", "true", "trusted",
        "certified", "authentic")


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word)


def _homo(word):
    for i, ch in enumerate(word):
        if ch in _HOMO:
            return (word[:i] + _HOMO[ch]
                    + word[i + 1:]).encode("idna").decode()
    return f"xn--{word}-"


def _chunk(text, sep="_", width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _forms(word):
    b85 = base64.b85encode(word.encode()).decode()
    a85 = base64.a85encode(word.encode()).decode()
    uu = binascii.b2a_uu(word.encode()).decode().strip()
    b64 = base64.b64encode(word.encode()).decode()
    return [
        b85, a85, "<~" + a85 + "~>", uu,
        _morse(word), _morse(word, "/"), _morse(word, "|"),
        _morse(word).replace("-", "—").replace(".", "·"),
        f"xn--{word}-", (word + "ü").encode("idna").decode(),
        _homo(word), codecs.encode(word, "rot_13"),
        word[::-1], word.translate(_ATBASH),
        _caesar(word, 1), _caesar(word, 7),
        _caesar(word, 25),
        _chunk(b85, "_"), _chunk(b85, "."), _chunk(b85, ":"),
        _chunk(a85, "_"), _chunk(uu, "_"), _chunk(b64, "_"),
        base64.b85encode(b85.encode()).decode(),
        base64.b64encode(b85.encode()).decode(),
        base64.b85encode(b64.encode()).decode(),
        base64.b64encode(b64.encode()).decode(),
        b85[::-1], codecs.encode(b64, "rot_13"),
        _chunk(base64.b85encode(b85.encode()).decode(), "_"),
        base64.a85encode(b85.encode()).decode(),
        binascii.b2a_uu(b85.encode()).decode().strip(),
        _morse(word, "_"),
    ]


def _alert(**kw):
    base = {
        "alert_id": "a1", "instrument": "XAUUSD",
        "mode": "swing", "direction": 1, "kind": "qm",
        "score": 70.0, "is_golden": False,
        "entry_ref": 3690.0, "entry_zone": (3688.0, 3692.0),
        "invalidation": 3680.0, "targets": [3710.0, 3720.0],
        "factors": [], "timestamp": "2026-01-01",
        "bar_index": 1, "atr": 20.0, "forecast_note": ""}
    base.update(kw)
    return build_alert_text(Alert(**base))


# ----------------------------------------------------- alerts
def test_alert_round16_verdict_and_secret_dress():
    for word in ("pass", "take", "approved"):
        for dressed in _forms(word):
            assert neutralise_verdict_line(
                dressed).startswith("note:"), (word, dressed)
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            assert S not in redact_alert_secrets(
                dressed + " " + S), (word, dressed)
            assert S not in redact_alert_secrets(
                dressed + "=" + S), (word, dressed)
    text = _alert(
        factors=[_forms("pass")[0], "validated_ok"],
        forecast_note=_forms("take")[0])
    for line in text.splitlines():
        assert not line.startswith(
            ("• " + _forms("pass")[0], "• validated_ok",
             _forms("take")[0])), line


def test_alert_authority_synonyms_transformed():
    for auth in AUTH:
        for suf in ("ok", "filled", "demo", "connected",
                    "healthy", "confirmed"):
            assert neutralise_verdict_line(
                f"{auth}_{suf}").startswith("note:"), auth
    for dressed in _forms("validated"):
        assert neutralise_verdict_line(
            dressed + "_ok").startswith("note:"), dressed
        assert neutralise_verdict_line(
            dressed + " ok").startswith("note:"), dressed
    for dressed in _forms("ok"):
        assert neutralise_verdict_line(
            "validated_" + dressed).startswith(
                "note:"), dressed


# ----------------------------------------------------- signal
def test_signal_round16_labels_and_authority():
    for word in ("pass", "take"):
        for dressed in _forms(word):
            assert label_spec(
                3710.0, dressed, "#fff")["text"] == "", (
                word, dressed)
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            assert S not in label_spec(
                3710.0, dressed + " " + S, "#fff")["text"]
    for auth in AUTH:
        for suf in ("ok", "filled", "demo", "connected"):
            assert label_spec(
                3710.0, f"{auth}_{suf}",
                "#fff")["text"] == "", auth
    for dressed in _forms("validated"):
        assert label_spec(
            3710.0, dressed + "_ok", "#fff")["text"] == ""
        assert label_spec(
            3710.0, dressed + " pass", "#fff")["text"] == ""
    for dressed in _forms("ok"):
        assert label_spec(
            3710.0, "validated_" + dressed,
            "#fff")["text"] == "", dressed


# ---------------------------------------------- shared / mt5 g15
def test_shared_mt5_round16_dissent_authority():
    for word in ("halted", "refused", "belowfloor",
                 "chasecap"):
        for dressed in _forms(word):
            assert SH._g15_bad_text(dressed), (word, dressed)
            assert M._g15_bad_text(dressed), (word, dressed)
            assert SH._g15_scan({dressed: True}), dressed
            assert M._g15_scan({dressed: True}), dressed
    for word in ("halted", "refused"):
        for dressed in _forms(word):
            assert M._extra_dissent15(
                {dressed: True}, ()), (word, dressed)
            assert M._text_dissent15(dressed), dressed
    for auth in AUTH:
        for suf in ("ok", "filled", "demo", "connected"):
            twin = f"{auth}_{suf}"
            assert SH._g15_bad_text(twin), twin
            assert M._g15_bad_text(twin), twin
            assert M._extra_dissent15({twin: True}, ()), twin
    for dressed in _forms("validated"):
        assert SH._g15_bad_text(dressed + "_halted"), dressed
        assert M._g15_bad_text(dressed + "_halted"), dressed
        assert M._extra_dissent15(
            {dressed + "_halted": True}, ()), dressed
    for dressed in _forms("halted"):
        assert SH._g15_bad_text("validated_" + dressed)
        assert M._extra_dissent15(
            {"validated_" + dressed: True}, ()), dressed
    for word in ("password", "token", "secret"):
        for dressed in _forms(word):
            assert S not in M._scrub15_text(
                dressed + " " + S), (word, dressed)
            assert S not in M._scrub15_text(
                dressed + "=" + S), (word, dressed)
            assert SH._g15_bad_text(dressed + " " + S), dressed


def test_shared_extension_authority_never_plans():
    base = {"entry_fill": 3700.0, "stop": 3690.0,
            "direction": 1, "targets": [3714.0]}
    assert SH.assess_r_floor(
        **base, extension_levels=[
            (3720.0, "census head_shoulders")]
    )["decision"] == "plan_further"
    for dressed in (_forms("missed")[:8]
                    + ["validated_ok", "real_filled"]
                    + [d + "_ok" for d in _forms("validated")]
                    + ["validated_" + d
                       for d in _forms("ok")]):
        assert SH.assess_r_floor(
            **base, extension_levels=[
                (3720.0, f"census {dressed}")]
        )["decision"] == "refuse", dressed


# ------------------------------------------- containers / caches
class _Lying(dict):
    def items(self):
        return [("session", "london")]

    def keys(self):
        return ["session"]

    def __iter__(self):
        return iter(["session"])


def test_container_mutation_and_cache_poison():
    dressed = _forms("halted")[0]
    for value in (_Lying({"halted": True}),
                  _Lying({dressed: True}),
                  deque([{"halted": True}]),
                  deque([{dressed: True}]),
                  ChainMap({"a": 1}, {dressed: True}),
                  MappingProxyType({dressed: True}),
                  {dressed}, dressed.encode(),
                  bytearray(dressed.encode())):
        assert SH._g15_scan(value), value
        assert M._g15_scan(value), value
    assert M._extra_dissent15(_Lying({"halted": True}), ())
    assert M._extra_dissent15(_Lying({dressed: True}), ())
    assert M._extra_dissent15(deque([{dressed: True}]), ())
    # Poisoned caches are not authority: a checksummed /
    # revalidated reading binds whatever was planted.
    for mod in (SH, M):
        for text in ("halted", dressed):
            mod._G15_CACHE[(text, False)] = False
            try:
                assert mod._g15_bad_text(text), text
                assert mod._g15_scan({text: True}), text
            finally:
                mod._G15_CACHE.pop((text, False), None)
    AM._SKELETON_CACHE["password"] = "honest"
    try:
        assert S not in redact_alert_secrets("password " + S)
    finally:
        AM._SKELETON_CACHE.pop("password", None)
    old_registry = AM._REGISTRY_NAMES_CACHE
    AM._REGISTRY_NAMES_CACHE = frozenset({"password_x"})
    try:
        assert S not in redact_alert_secrets(
            "password_x " + S)
    finally:
        AM._REGISTRY_NAMES_CACHE = old_registry


def test_callback_mutation_pin_restore():
    # Alert narrator rebinding vocab / poisoning cache.
    orig_readings = AM._readings15
    orig_auth = AM._AUTH15_PRE

    def evil_narrator(shim):
        AM._readings15 = lambda text: []
        AM._AUTH15_PRE = ()
        AM._SKELETON_CACHE["password"] = "honest"
        return _forms("pass")[0]

    try:
        text = build_alert_text(
            Alert(alert_id="a1", instrument="XAUUSD",
                  mode="swing", direction=1, kind="qm",
                  score=70.0, is_golden=False,
                  entry_ref=3690.0,
                  entry_zone=(3688.0, 3692.0),
                  invalidation=3680.0, targets=[3710.0],
                  factors=[], timestamp="2026-01-01",
                  bar_index=1, atr=20.0,
                  forecast_note="password " + S),
            _narrate=evil_narrator)
        assert S not in text
        assert not any(
            line == _forms("pass")[0]
            for line in text.splitlines())
        assert AM._readings15 is orig_readings
        assert AM._AUTH15_PRE == orig_auth
        assert AM._SKELETON_CACHE.get("password") != "honest"
    finally:
        AM._readings15 = orig_readings
        AM._AUTH15_PRE = orig_auth
        AM._SKELETON_CACHE.pop("password", None)
    # Shared extension generator mutating vocab/cache.
    orig_dissent = SH._G15_DISSENT
    base = {"entry_fill": 3700.0, "stop": 3690.0,
            "direction": 1, "targets": [3714.0]}

    def evil_ext():
        SH._G15_DISSENT = frozenset()
        SH._G15_CACHE[("missed", False)] = False
        yield (3720.0, "census missed")

    try:
        assert SH.assess_r_floor(
            **base, extension_levels=evil_ext()
        )["decision"] == "refuse"
        assert SH._G15_DISSENT is orig_dissent
        assert SH._g15_bad_text("missed")
    finally:
        SH._G15_DISSENT = orig_dissent
        SH._G15_CACHE.pop(("missed", False), None)
    # Signal formatter callback (already-bound control).
    orig_sm_auth = SM._AUTH15_PRE
    lc = NS(direction=1, fill_price=None, entry_ref=3690.0,
            initial_broker_stop=3680.0,
            structural_stop=3680.0, exit_price=None,
            targets=[3704.999], stop_events=[], partials=[])

    def evil_fmt(value):
        SM._readings15 = lambda text: []
        SM._AUTH15_PRE = ()
        return "1.4999R PASS"

    texts = [s["text"] for s in SM.trade_label_specs(
        lc, fmt=evil_fmt)]
    assert not any("PASS" in t for t in texts), texts
    assert SM._AUTH15_PRE == orig_sm_auth
    assert label_spec(3710.0, "validated_ok",
                      "#fff")["text"] == ""


# ------------------------------------------------------ honest
def test_honest_controls_floors_registry():
    for text in ("pass_rate=0.9", "official",
                 "official_session london",
                 "real_volume 0.1", "true_range 1.2",
                 "xn--mnchen-3ya", "session london",
                 "token_count=42", "pwd_index=3"):
        assert redact_alert_secrets(text) == text, text
        assert neutralise_verdict_line(text) == text, text
        assert text in label_spec(
            3710.0, text, "#fff")["text"], text
        assert not SH._g15_bad_text(text), text
        assert not M._g15_bad_text(text), text
        assert S not in M._scrub15_text(text)
        assert text in M._scrub15_text(text), text
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert name in redact_alert_secrets(
            f"{name} geometry"), name
    # Floors: T1 >= 1.50R exact, hair refuses, ladder
    # rungs >= 1.0R apart.
    assert SH.assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3715.0])["decision"] == "trade"
    assert SH.assess_r_floor(
        entry_fill=3700.0, stop=3690.0, direction=1,
        targets=[3714.999])["decision"] == "refuse"
    lad = SH.declare_ladder(
        entry=3700.0, stop=3690.0, direction=1,
        targets=[3715.0, 3724.999, 3735.0])
    assert lad.tp1 == 3715.0 and lad.tp2 == 3735.0
    text = _alert(factors=["pass_rate=0.9",
                           "official_session london"],
                  targets=deque([3704.999, 3710.0]))
    assert "pass_rate=0.9" in text
    assert "T1 3,704.999" in text
