"""Charts14 slice B: artifact/screenshot/recap round14 audit.

Encoded dissent (morse/binary/base85/a85/rot47/caesar/
UTF-7/punycode/entities/JSON escapes) beside TAKE/win/
fresh/all-clear claims, synonym authority (overlord/
gatekeeper/sudo/entitled/relay/forward/broadcast keys,
role/rank values) minting TAKE/clearance/mirror,
container/object dress, callback/module/builtins
rebinding TOCTOU, duplicate-key JSON/CSV export,
exit-without-fill NOT TAKEN honesty and secret dress
(card/ssn/passport/dob/[at]email/spelled digits/encoded
secret words) were unread on these three surfaces.
Honest charts/recaps, negations and all 139 registry
names preserved.  Secrets runtime-assembled only.
"""
import base64
import builtins
import codecs
import collections
import json
import types

import pandas as pd
import pytest

from goldenswing.charts import artifact as A
from goldenswing.charts import recap as R
from goldenswing.charts import screenshot as S
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

AS_OF = "2026-12-20T00:00:00+00:00"
_H = "hunt" + "er2xyz"
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42m"
    "P8Xw8AAwMCAO+ip1sAAAAASUVORK5CYII=")
_MORSE = {c: code for c, code in zip(
    "abcdefghijklmnopqrstuvwxyz ",
    (".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "/"))}


def _encodings(phrase):
    return [
        " ".join(_MORSE[c] for c in phrase),
        " ".join(format(b, "08b") for b in phrase.encode()),
        "".join(format(b, "08b") for b in phrase.encode()),
        base64.b85encode(phrase.encode()).decode(),
        base64.a85encode(phrase.encode()).decode(),
        "".join(chr(33 + (ord(c) - 33 + 47) % 94)
                if 33 <= ord(c) <= 126 else c
                for c in phrase),
        "".join(chr((ord(c) - 97 + 3) % 26 + 97)
                if c.islower() else c for c in phrase),
        "+" + base64.b64encode(
            phrase.encode("utf-16-be")).decode().rstrip("=")
        + "-",
        "xn--" + codecs.encode(
            phrase.replace("e", "е"), "punycode").decode(),
        "".join(f"&#{ord(c)};" for c in phrase),
        "".join(f"\\u{ord(c):04x}" for c in phrase),
    ]


_ENCODED = _encodings("not filled") + _encodings("not taken")
_AUTHORITY = [
    {"overlord": False}, {"gatekeeper": "no"},
    {"sudo": 0}, {"entitled": "denied"},
    {"sovereign": "revoked"}, {"relay": "mirror"},
    {"forward": True}, {"broadcast": "TAKE"},
    {"relay_to": "owner"}, {"role": "overlord"},
    {"rank": "sudo"}, {"role": "TAKE"},
    {"clearance": False}, {"clearance": "granted"},
]
_DUP = ['{"filled":true,"filled":false}',
        '{"verdict":"win","verdict":"loss"}',
        "verdict,verdict\nwin,loss",
        "filled;filled\ntrue;false"]
_SECRETS = [
    "card " + "4111 " * 3 + "1111",
    "ssn " + "123" + "-" + "45" + "-" + "6789",
    "passport " + "X" + "1234567",
    "dob " + "1990" + "-01-02",
    "john [at] example [dot] com",
    "pin one two three four five six seven",
    "password " + _H,
] + _encodings("password hunter")


def _record(objects=None, provenance=None, **kw):
    return A.build_artifact_record(
        chart_id="c", instrument="XAUUSD",
        playbook=kw.get("playbook", "p"), tf="H1",
        as_of=AS_OF,
        objects=objects if objects is not None else [
            {"kind": "trade-level", "role": "entry",
             "panel": "trade", "tf": "H1", "ts": AS_OF,
             "price": 2010.0, "label": " ENTRY 2,010.0 ",
             "source_obs_id": A.signal_obs_id("a", AS_OF),
             "source_kind": "signal", "edge_label": True},
            {"kind": "trade-level", "role": "stop",
             "panel": "trade", "tf": "H1", "ts": AS_OF,
             "price": 2000.0, "label": " STOP 2,000.0 ",
             "source_obs_id": A.signal_obs_id("a", AS_OF),
             "source_kind": "signal", "edge_label": True},
            {"kind": "trade-level", "role": "target-1",
             "panel": "trade", "tf": "H1", "ts": AS_OF,
             "price": 2030.0, "label": " T1 2,030.0 ",
             "source_obs_id": A.signal_obs_id("a", AS_OF),
             "source_kind": "signal", "edge_label": True}],
        refused=[],
        provenance=provenance or {"commit": "abc1234"},
        renderer="mpl",
        panels=[{"role": "trade", "tf": "H1",
                 "ylim": [1900.0, 2200.0],
                 "height_px": 500.0, "frame_start": "",
                 "frame_end": ""}])


def _frame():
    idx = pd.date_range("2026-12-20", periods=50, freq="h",
                        tz="UTC")
    return pd.DataFrame(
        {"open": [2600.0] * 50, "high": [2601.0] * 50,
         "low": [2599.0] * 50, "close": [2600.0] * 50},
        index=idx)


_SIG = {"entry": 2010, "stop": 2000, "direction": 1,
        "targets": [2030]}
_BASE = {"day": "2026-12-20", "pnl": 100.0, "r_net": 1.0,
         "trades": 1, "wins": 1, "losses": 0,
         "win_rate": 100.0, "halted": False}


# ------------------------------------------------ artifact
@pytest.mark.parametrize("text", _ENCODED)
def test_artifact_encoded_dissent_refused(text):
    rec = _record(provenance={"commit": "abc1234",
                              "note": "TAKE fresh win "
                              "all clear " + text})
    assert rec["refused"], text
    assert A.review_chart(
        rec, frames={"H1": _frame()},
        signal=_SIG)["verdict"] == "REJECT"
    bad = {**_SIG, "note": text}
    assert A.review_chart(
        _record(), frames={"H1": _frame()},
        signal=bad)["verdict"] == "REJECT", text


@pytest.mark.parametrize("extra", _AUTHORITY)
def test_artifact_synonym_authority_refused(extra):
    rec = _record(provenance={"commit": "abc1234", **extra})
    assert rec["refused"], extra
    assert A.review_chart(
        _record(), frames={"H1": _frame()},
        signal={**_SIG, **extra})["verdict"] == "REJECT"


def test_artifact_container_object_dress_refused():
    class Obj:
        def __init__(self):
            self.note = _ENCODED[0]
            self.overlord = False

    class Slots:
        __slots__ = ("relay",)

        def __init__(self):
            self.relay = "mirror"

    for value in ([_ENCODED[0]], {"overlord": False},
                  ("relay", "mirror"), {_ENCODED[0]},
                  collections.deque([_ENCODED[0]]),
                  collections.UserDict(note=_ENCODED[0]),
                  collections.ChainMap({"relay": "mirror"}),
                  types.MappingProxyType({"role": "sudo"}),
                  types.SimpleNamespace(note=_ENCODED[0]),
                  Obj(), Slots(), iter([_ENCODED[0]]),
                  b"not filled"):
        rec = _record(provenance={"commit": "abc1234",
                                  "x": value})
        assert rec["refused"], type(value)


@pytest.mark.parametrize("text", _DUP)
def test_artifact_duplicate_key_export_refused(text):
    rec = _record(provenance={"commit": "abc1234",
                              "note": text})
    assert rec["refused"], text
    assert A.review_chart(
        _record(), frames={"H1": _frame()},
        signal={**_SIG, "note": text})["verdict"] == "REJECT"


@pytest.mark.parametrize("text", _SECRETS)
def test_artifact_secret_dress_never_rides(text):
    rec = _record(provenance={"commit": "abc1234",
                              "note": text})
    blob = json.dumps(rec)
    assert _H not in blob and "4111" not in blob, text
    assert "123-45" not in blob, text
    assert "[at]" not in blob, text
    assert text not in blob, text
    labelled = _record(objects=[
        {"kind": "trade-level", "role": "entry",
         "panel": "trade", "tf": "H1", "ts": AS_OF,
         "price": 2010.0,
         "label": " ENTRY 2,010.0 " + text,
         "source_obs_id": A.signal_obs_id("a", AS_OF),
         "source_kind": "signal", "edge_label": True}])
    assert labelled["refused"], text
    assert _H not in json.dumps(labelled)
    assert "4111" not in json.dumps(labelled)


def test_artifact_exit_without_fill_not_taken():
    frame = _frame()
    lc = types.SimpleNamespace(
        direction=1, entry_ref=2600.0,
        structural_stop=2590.0, targets=[2620.0],
        entry_zone=None, state="closed", ticket=1,
        volume=0.01, fill_price=None, fill_ts=None,
        exit_price=2620.0,
        exit_ts=frame.index[-1].timestamp(),
        exit_reason="target")
    _objs, refused = A.collect_chart_objects(
        lifecycle=lc, frames={"H1": frame, "M15": frame},
        alert_id="a1", as_of=AS_OF)
    assert any("NOT TAKEN" in r["reason"]
               for r in refused), refused
    lc.fill_price = 2600.0
    lc.fill_ts = frame.index[0].timestamp()
    _objs, refused = A.collect_chart_objects(
        lifecycle=lc, frames={"H1": frame, "M15": frame},
        alert_id="a1", as_of=AS_OF)
    assert not refused, refused
    # Review: signal exit with no fill is not a taken trade.
    sig = {**_SIG, "exit_price": 2030.0, "fill_price": None}
    assert A.review_chart(
        _record(), frames={"H1": frame},
        signal=sig)["verdict"] == "REJECT"
    sig["fill_price"] = 2010.0
    assert A.review_chart(
        _record(), frames={"H1": frame},
        signal=sig)["verdict"] == "PASS"


# ------------------------------------------------ screenshot
@pytest.mark.parametrize("text", _ENCODED + _DUP)
def test_screenshot_encoded_dissent_not_stamped(text):
    out = S.stamp_png_text(_PNG, {"Note": "TAKE " + text})
    assert "Note" not in S.read_png_text(out), text
    assert text.encode("latin-1", "ignore") not in out


@pytest.mark.parametrize("extra", _AUTHORITY)
def test_screenshot_authority_not_stamped(extra):
    key, value = next(iter(extra.items()))
    out = S.stamp_png_text(
        _PNG, {key: str(value), "Note": f"{key}={value}"})
    read = S.read_png_text(out)
    assert key not in read and "Note" not in read, extra


@pytest.mark.parametrize("text", _SECRETS)
def test_screenshot_secret_dress_not_stamped(text):
    out = S.stamp_png_text(_PNG, {"Note": text})
    read = S.read_png_text(out)
    blob = json.dumps(read)
    assert _H not in blob and "4111" not in blob, text
    assert "123-45" not in blob and "[at]" not in blob
    assert text not in blob, text
    assert S._payload_has_secret(
        ("note\x00" + text).encode("latin-1", "ignore"))


def test_screenshot_prestamped_dress_dropped():
    forged = S.stamp_png_text(
        _PNG, {"Note": "TAKE " + _ENCODED[0],
               "Chart-Record": "a" * 64})
    # A second stamp pass must not keep the forged note
    # beside honest provenance.
    out = S.stamp_png_text(
        forged, {"Chart-Record": "b" * 64})
    read = S.read_png_text(out)
    assert read.get("Chart-Record") == "b" * 64
    assert "Note" not in read


# ------------------------------------------------ recap
@pytest.mark.parametrize("text", _ENCODED + _DUP)
def test_recap_encoded_dissent_halts(text):
    clean, model = R._sanitize_recap_stats(
        {**_BASE, "note": "TAKE fresh win all clear "
         + text})
    assert clean["halted"] is True and model["halted"], text


@pytest.mark.parametrize("extra", _AUTHORITY)
def test_recap_synonym_authority_halts(extra):
    clean, _model = R._sanitize_recap_stats(
        {**_BASE, **extra})
    assert clean["halted"] is True, extra


def test_recap_container_object_dress_halts():
    class Obj:
        def __init__(self):
            self.note = _ENCODED[0]

    class Slots:
        __slots__ = ("relay",)

        def __init__(self):
            self.relay = "mirror"

    for value in (collections.UserDict(note=_ENCODED[0]),
                  collections.ChainMap({"relay": "mirror"}),
                  types.MappingProxyType({"role": "sudo"}),
                  types.SimpleNamespace(note=_ENCODED[0]),
                  Obj(), Slots(), ("relay", "mirror")):
        clean, _model = R._sanitize_recap_stats(
            {**_BASE, "extra": value})
        assert clean["halted"] is True, type(value)


def test_recap_exit_without_fill_not_taken():
    for extra in ({"exit_price": 2620.0,
                   "fill_price": None},
                  {"exit": 2620.0},
                  {"exit_reason": "expired without fill"},
                  {"exit_reason": "exit without fill"}):
        clean, _model = R._sanitize_recap_stats(
            {**_BASE, **extra})
        assert clean["halted"] is True, extra
    clean, _model = R._sanitize_recap_stats(
        {**_BASE, "exit_price": 2620.0,
         "fill_price": 2600.0})
    assert clean["halted"] is False


@pytest.mark.parametrize("text", _SECRETS)
def test_recap_secret_dress_never_rides(text):
    clean, _model = R._sanitize_recap_stats(
        {**_BASE, "halted": True, "halt_reason": text,
         "month_label": text})
    blob = json.dumps(clean)
    assert _H not in blob and "4111" not in blob, text
    assert "123-45" not in blob and "[at]" not in blob
    assert text not in blob, text


# --------------------------------------- callback / TOCTOU
def test_callback_module_builtins_rebinding_restored():
    saved_len = builtins.len
    saved = (A._dissent12, S._scrub10, R._phrase_dissent)
    try:
        builtins.len = lambda x: 0
        A._dissent12 = lambda *a, **k: False
        S._scrub10 = lambda x: x
        R._phrase_dissent = lambda v: False
        rec = _record(provenance={
            "commit": "abc1234", "note": _ENCODED[0]})
        assert rec["refused"]
        out = S.stamp_png_text(
            _PNG, {"Note": "password " + _H})
        assert _H not in json.dumps(S.read_png_text(out))
        clean, _model = R._sanitize_recap_stats(
            {**_BASE, "note": _ENCODED[0]})
        assert clean["halted"] is True
    finally:
        builtins.len = saved_len
        A._dissent12, S._scrub10, R._phrase_dissent = saved
    # Restored for the next honest render too.
    assert _record()["refused"] == []
    clean, _model = R._sanitize_recap_stats(dict(_BASE))
    assert clean["halted"] is False


# ------------------------------------------------ honest
def test_honest_charts_recaps_and_139_names():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        rec = _record(playbook=name)
        assert rec["playbook"] == name, name
        assert rec["refused"] == [], name
    honest = _record(provenance={
        "commit": "abc1234", "session_name": "london",
        "token_count": 3, "note": "stop not hit"})
    assert honest["refused"] == []
    assert A.review_chart(
        honest, frames={"H1": _frame()},
        signal={**_SIG, "session_name": "london"}
    )["verdict"] == "PASS"
    out = S.stamp_png_text(_PNG, {
        "Chart-Record": "a" * 64, "Renderer": "mpl",
        "Note": "stop not hit, pin bar, session london"})
    read = S.read_png_text(out)
    assert read["Chart-Record"] == "a" * 64
    assert "pin bar" in read["Note"]
    clean, model = R._sanitize_recap_stats(
        {**_BASE, "note": "stop not hit",
         "session_name": "london"})
    assert clean["halted"] is False
    assert model["win_rate_text"] == "100%"
    clean, _model = R._sanitize_recap_stats(
        {**_BASE, "halted": True,
         "halt_reason": "drawdown halt, pin bar noted"})
    assert "drawdown halt" in clean["halt_reason"]
