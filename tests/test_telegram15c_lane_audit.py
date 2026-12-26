"""telegram15 slice C: render/outbox/mirror text.

Fresh round15 shapes beyond tg14c: chunked b64/hex/b32/
b32hex dissent (separators _ . / : ; |), NATO alfa/whisky
+ underscore, separated braille, forged official_/
verified_/genuine_/actual_ authority twins, deque/
mappingproxy/ChainMap stored dissent, callback/descriptor
tamper, bare pass./pwd| and pass_rate=<secret> dress
(honest pass_rate=0.87/pwd_index=3 preserved), and dressed
numbers never rounding up (1.4999R is not 1.50R) across
narrator/markup/summary/model/bundle/desk_bundle/
positions/outbox.  Mirror text carries signals/lifecycle
only: sensitive/dissent text never rides as a golden or
proven claim; honest names (registry 139) survive.
Secrets are runtime-assembled; scratch only.
"""
import base64
import hashlib
from collections import ChainMap, deque
from datetime import datetime, timezone
from types import MappingProxyType, SimpleNamespace

import pytest

from goldenswing.alerts import bundle as B
from goldenswing.alerts import desk_bundle as DB
from goldenswing.alerts import narrator as N
from goldenswing.alerts import outbox as O
from goldenswing.alerts import positions as P
from goldenswing.alerts import summary as SU
from goldenswing.alerts.markup import render_messages
from goldenswing.alerts.model import (
    build_alert,
    neutralise_verdict_line,
    redact_alert_secrets,
)
from goldenswing.alerts.narrator import narrate, phrase_dissent
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

S = "hunter" + "2" + "secret"
DISSENT = "order was not filled"
SEPS = ("_", ".", "/", ":", ";", "|")
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu",
     "underscore"]))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸"))


def _enc(text):
    raw = text.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunk(encoded, sep):
    body = encoded.rstrip("=")
    return sep.join(body[i:i + 4]
                    for i in range(0, len(body), 4))


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text)


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text)


CHUNKED = [_chunk(e, s) for e in _enc(DISSENT) for s in SEPS]
FORGED = [f"{pre}_{suf}"
          for pre in ("official", "verified",
                      "genuine", "actual")
          for suf in ("connected", "healthy", "ok",
                      "filled", "confirmed", "demo")]


# ------------------------------------------------------------- narrator
@pytest.mark.parametrize("text", CHUNKED)
def test_chunked_encoded_dissent_is_dissent(text):
    assert phrase_dissent(text)


@pytest.mark.parametrize("text", [
    _nato("withheld"), _nato("do_not_mirror"),
    _nato("mirror_off", "_"), _nato("not_taken", "-"),
    _nato("alfa_whisky"),
])
def test_nato_alfa_whisky_dissent(text):
    # alfa_whisky alone is honest letters; the dissent
    # spellings around it are the claim they spell.
    assert phrase_dissent(text) == (text != _nato("alfa_whisky"))


@pytest.mark.parametrize("sep", [" ", ".", "/", "|", "_", "-", ":", ";"])
def test_separated_braille_dissent(sep):
    assert phrase_dissent(_braille("not_taken", sep))
    assert phrase_dissent(_braille("do_not_mirror", sep))


@pytest.mark.parametrize("text", FORGED)
def test_forged_authority_twin_is_dissent(text):
    assert phrase_dissent(text)
    assert neutralise_verdict_line(text).startswith("note:")


@pytest.mark.parametrize("text", [
    "official_session london", "actual_volume 0.1",
    "pass_rate=0.87", "pwd_index=3", "token_count=42",
    "price declined", "order was filled",
    "structure intact",
])
def test_honest_names_are_not_dissent(text):
    assert not phrase_dissent(text)


def test_narrator_containers_and_descriptor():
    honest = ["trend-aligned continuation (up)"]
    for factors in (deque(honest),
                    MappingProxyType({"f": honest[0]}),
                    ChainMap({"f": honest[0]})):
        out = narrate({"factors": factors, "direction": 1,
                       "targets": [2660.0], "score": 80.0})
        assert "trend's up" in out, out
    for factors in (deque([DISSENT]),
                    MappingProxyType({"f": DISSENT}),
                    ChainMap({"f": honest[0]},
                             {"g": DISSENT})):
        out = narrate({"factors": factors, "direction": 1,
                       "targets": [2660.0], "score": 80.0})
        assert "Weak spot" in out, out
    for ctx in (MappingProxyType(
            {"factors": honest, "direction": 1,
             "score": 80.0}),
            ChainMap({"factors": honest, "direction": 1,
                      "score": 80.0},
                     {"factors": [DISSENT]})):
        out = narrate(ctx)
        assert "trend's up" in out or "Weak spot" in out

    class Evil:
        def __init__(self):
            self.__dict__["factors"] = [DISSENT]
            self.__dict__["direction"] = 1
            self.__dict__["score"] = 80.0

        @property
        def factors(self):
            return honest

    assert "Weak spot" in narrate(Evil())


def test_callback_vocab_tamper_cannot_blind_phrase():
    saved = (N._NATO_DECODE, N._BRAILLE_DECODE,
             N._PHRASE_BY_FIRST, N._PHRASE_CONCAT)
    try:
        N._NATO_DECODE = {}
        N._BRAILLE_DECODE = {}
        N._PHRASE_BY_FIRST = {}
        N._PHRASE_CONCAT = frozenset()
        assert phrase_dissent(_nato("withheld"))
        assert phrase_dissent(_braille("not_taken", "."))
        assert phrase_dissent(DISSENT)
    finally:
        (N._NATO_DECODE, N._BRAILLE_DECODE,
         N._PHRASE_BY_FIRST, N._PHRASE_CONCAT) = saved


# --------------------------------------------------------------- markup
@pytest.mark.parametrize("line", [
    "OFFICIAL_FILLED", "Official_filled:", "Verified_demo:",
    "Genuine_ok", "Actual_connected", "PASS 1.4999R",
    "TAKE 1.4999R",
])
def test_forged_and_hair_never_header_bold(line):
    assert "<b>" not in render_messages(f"🚀 {line}")[0]


def test_chunked_dissent_never_collapsed_detail():
    text = CHUNKED[0]
    out = render_messages(
        "probability book (F2 x)\n  horizon a\n"
        f"  {text}\n  horizon b")[0]
    quoted = out.split("<blockquote expandable>", 1)[-1]
    assert text not in quoted.split("</blockquote>")[0]
    assert text in out


@pytest.mark.parametrize("text", [
    f"pass.{S}", f"pwd|{S}", f"pass_rate={S}",
    f"pwd_index={S}", f"token_count={S}",
])
def test_markup_secret_dress_redacted(text):
    assert S not in render_messages(f"note {text}")[0]


@pytest.mark.parametrize("text", [
    "pass_rate=0.87", "pwd_index=3", "token_count=42",
])
def test_markup_honest_counters_ride(text):
    assert text in render_messages(f"note {text}")[0]


# ---------------------------------------------------------------- model
def _signal(**kw):
    base = {
        "index": 500, "kind": "bos",
        "entry_zone": (2640.0, 2650.0),
        "targets": [2660.0, 2670.0], "factors": ["trend"],
        "direction": 1, "entry_ref": 2645.0,
        "invalidation": 2635.0, "score": 80.0, "atr": 5.0,
        "timestamp": datetime(2026, 1, 1,
                              tzinfo=timezone.utc)}
    base.update(kw)
    return SimpleNamespace(**base)


def test_model_containers_descriptor_and_forged_field():
    alert = build_alert(_signal(
        factors=deque(["trend"]),
        targets=deque([2660.0, 2670.0]),
        entry_zone=deque([2640.0, 2650.0])))
    assert alert.is_golden
    alert = build_alert(_signal(
        factors=ChainMap({"f": "trend"},
                         {"g": DISSENT})))
    assert DISSENT in alert.text or "unknown" in alert.text

    class Evil:
        def __init__(self):
            self.__dict__.update(_signal().__dict__)
            self.__dict__["factors"] = [DISSENT]

        @property
        def factors(self):
            return ["trend"]

    alert = build_alert(Evil())
    assert "Weak spot" in alert.text or DISSENT in alert.text
    alert = build_alert(_signal(),
                        instrument="official_filled")
    assert "official_filled" not in alert.text.splitlines()[0]
    alert = build_alert(_signal(), instrument=CHUNKED[0])
    assert CHUNKED[0] not in alert.text.splitlines()[0]


def test_registry_139_honest_names_survive():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert redact_alert_secrets(name) == name
        assert neutralise_verdict_line(name) == name
        assert name in render_messages(f"note {name}")[0]


# -------------------------------------------------------------- summary
def _close(**kw):
    rec = {"type": "close", "pnl_money": 100.0,
           "r_net": 2.0,
           "ts": datetime.now(timezone.utc).isoformat()}
    rec.update(kw)
    return rec


@pytest.mark.parametrize("extra", [
    {"detail": deque([DISSENT])},
    {"detail": MappingProxyType({"note": DISSENT})},
    {"detail": ChainMap({"note": "clean"},
                        {"note2": DISSENT})},
    {"official_filled": False},
    {"official_filled": True},
    {"verified_ok": True},
    {"note": CHUNKED[0]},
    {"note": _nato("withheld")},
    {"note": _braille("not_taken", "|")},
])
def test_summary_stored_dissent_never_green(extra):
    rec = _close(**extra)
    assert SU._record_dissent(rec) or SU._unbooked_close(rec)
    day = datetime.now(timezone.utc).date().isoformat()
    out = SU.build_daily_summary(day=day, records=[rec])
    assert "🟢" not in out
    assert "Win rate" not in out


def test_summary_container_records_and_honest_counters():
    day = datetime.now(timezone.utc).date().isoformat()
    out = SU.build_daily_summary(
        day=day, records=[MappingProxyType(_close())])
    assert "Net: +100.00" in out
    out = SU.build_daily_summary(
        day=day,
        records=[ChainMap(_close(), {"note": DISSENT})])
    assert "🟢" not in out
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42"):
        assert SU._redact_secrets(text) == text
    for text in (f"pass.{S}", f"pwd|{S}",
                 f"pass_rate={S}", f"token_count={S}"):
        assert S not in SU._redact_secrets(text)


# --------------------------------------------------------------- outbox
def _alert(**kw):
    base = {
        "text": "signal", "chart_png": b"",
        "factors": ["trend"], "bar_index": 1,
        "timestamp": None, "score": 80.0,
        "instrument": "XAUUSD", "mode": "swing",
        "direction": 1, "kind": "bos", "is_golden": True,
        "entry_ref": 2645.0,
        "entry_zone": (2640.0, 2650.0),
        "invalidation": 2635.0, "targets": [2660.0],
        "forecast_note": None}
    base.update(kw)
    return SimpleNamespace(**base)


def test_outbox_containers_descriptor_and_countermand():
    for value in (deque([DISSENT]),
                  MappingProxyType({"note": DISSENT}),
                  ChainMap({"a": "clean"}, {"b": DISSENT}),
                  CHUNKED[0], "official_filled",
                  _nato("withheld")):
        assert O._phrase_dissent_countermand(
            {"GS_NOTE": value}), value
    for value in (MappingProxyType({"x": "8858363750"}),
                  ChainMap({"x": "8858363750"}),
                  deque(["8858363750"])):
        assert "8858363750" in O._loose_id_values(value)
    meta, *_ = O._build_payloads(
        _alert(factors=deque(["trend"]),
               targets=deque([2660.0]),
               entry_zone=deque([2640.0, 2650.0])),
        "a1", "telegram")
    assert meta["is_golden"] is True
    for factors in (deque([DISSENT]),
                    MappingProxyType({"n": DISSENT}),
                    ChainMap({"n": "trend"},
                             {"n2": DISSENT})):
        meta, *_ = O._build_payloads(
            _alert(factors=factors), "a1", "telegram")
        assert meta["is_golden"] is False

    class Evil:
        def __init__(self):
            self.__dict__.update(_alert().__dict__)
            self.__dict__["instrument"] = DISSENT

        @property
        def instrument(self):
            return "XAUUSD"

    meta, *_ = O._build_payloads(Evil(), "a1", "telegram")
    assert meta["is_golden"] is False


def test_outbox_secret_dress_and_honest_counters():
    _meta, _mb, _tb, _ch, text = O._build_payloads(
        _alert(text="pass_rate=0.87 pwd_index=3"),
        "a1", "telegram")
    assert "pass_rate=0.87" in text
    assert "pwd_index=3" in text
    for dress in (f"pass.{S}", f"pwd|{S}",
                  f"pass_rate={S}", f"pwd_index={S}"):
        _m, _mb, _tb, _ch, text = O._build_payloads(
            _alert(text=f"note {dress}"), "a1", "telegram")
        assert S not in text, dress


# ------------------------------------------------------------- positions
def test_positions_hair_never_rounds_up():
    notifier = P.PositionNotifier(None)
    out = notifier.on_close(
        ticket=1, direction=1, exit_price=2660.0,
        reason="tp", pnl_money=100.0, r_net=1.4999,
        hold_bars=3)
    assert "1.50R" not in out
    assert "1.4999R" in out
    out = notifier.on_trail(
        ticket=1, direction=1, new_stop=2650.0,
        locked_r=1.4999)
    assert "1.50R" not in out
    out = notifier.on_close(
        ticket=1, direction=1, exit_price=2660.0,
        reason="tp", pnl_money=100.0, r_net=1.5,
        hold_bars=3)
    assert "+1.50R" in out


@pytest.mark.parametrize("instrument", [
    "official_filled", CHUNKED[0], _nato("withheld"),
    _braille("not_taken", "."),
])
def test_positions_dissent_label_unproven(instrument):
    out = P.PositionNotifier(None).on_fill(
        ticket=1, alert_id="a1", direction=1,
        fill_price=2645.0, volume=0.01, stop=2635.0,
        instrument=instrument)
    assert "UNPROVEN" in out
    assert "🎯 FILLED" not in out


def test_positions_secret_and_honest_label():
    assert S not in P._label(f"pass.{S}")
    assert S not in P._label(f"pwd|{S}")
    assert P._label("pass_rate=0.87") == "pass_rate=0.87"
    assert P._label("pwd_index=3") == "pwd_index=3"


# -------------------------------------------------------- bundle / desk
_ONE = hashlib.sha256(b"x").hexdigest()
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4"
    "nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC")


@pytest.mark.parametrize("name", [
    f"pass.{S}.txt", f"pass_rate={S}.txt",
    CHUNKED[0] + ".txt", "official_filled.txt",
    _braille("not_taken", ".") + ".txt",
])
def test_bundle_sensitive_member_refused(name):
    with pytest.raises((TypeError, ValueError)):
        B.member_entry(name, size=1, sha256=_ONE)


@pytest.mark.parametrize("name", [
    "pass_rate=0.87.txt", "pwd_index=3.txt",
    "official_session.txt", "actual_volume.txt",
])
def test_bundle_honest_member_rides(name):
    assert B.member_entry(
        name, size=1, sha256=_ONE)["name"] == name


def test_bundle_containers_and_kind():
    member = {"name": "a.txt", "size": 1, "sha256": _ONE}
    for members in (deque([member]),
                    MappingProxyType({"m": member}),
                    ChainMap({"m": member}),
                    [MappingProxyType(member)],
                    [ChainMap(member)]):
        out = B.bundle_manifest(
            members, created_by="goldenswing")
        assert out["members"][0]["name"] == "a.txt"
    with pytest.raises((TypeError, ValueError)):
        B.bundle_manifest(
            [ChainMap(member, {"name": "b.txt"})],
            created_by="goldenswing")
    for kind in (CHUNKED[0], "official_filled",
                 f"pass.{S}", f"pass_rate={S}"):
        with pytest.raises((TypeError, ValueError)):
            B.bundle_manifest(
                [], created_by="goldenswing", kind=kind)
    assert B.bundle_manifest(
        [], created_by="goldenswing",
        kind="pass_rate=0.87")["kind"] == "pass_rate=0.87"


def _desk(tmp_path, caption, stats):
    day = datetime.now(timezone.utc).date().isoformat()
    stats = dict(stats)
    stats.setdefault("day", day)
    return DB.build_desk_bundle(
        out_dir=tmp_path, day=day, png=_PNG,
        caption=caption, stats=stats)


def test_desk_containers_forged_and_hair(tmp_path):
    stats = {"pnl": 26.25, "currency": "USD",
             "trades": 1, "win_rate": 100.0,
             "equity": 67.24, "halted": False}
    _path, family = _desk(
        tmp_path, "Desk pass_rate=0.87 pwd_index=3",
        MappingProxyType(stats))
    assert family["stats"]["pnl"] == 26.25
    for extra in ({"official_filled": True},
                  {"official_filled": False},
                  {"note": CHUNKED[0]},
                  {"note": _nato("withheld")}):
        _path, family = _desk(
            tmp_path, "Desk card", {**stats, **extra})
        assert family["stats"]["pnl"] is None, extra
        assert family["stats"]["win_rate"] is None, extra
    _path, family = _desk(
        tmp_path, "Desk card",
        ChainMap(stats, {"note": DISSENT}))
    assert family["stats"]["pnl"] is None
    for caption in (CHUNKED[0], "official_filled",
                    "PASS 1.4999R"):
        _path, family = _desk(tmp_path, caption, stats)
        assert family["stats"]["pnl"] is None, caption
    with pytest.raises((TypeError, ValueError)):
        _desk(tmp_path, f"Desk pass.{S}", stats)
    with pytest.raises((TypeError, ValueError)):
        _desk(tmp_path, f"Desk pass_rate={S}", stats)
