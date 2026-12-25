"""Charts round14 slice C: tv_page / safe_json /
signal_model / intelligence.charts audit.

Web14 added _dissent14/_scrub14 to desk/signal/evidence/
reader/study_page; these four surfaces still read encoded
dissent (morse/binary/base85/a85/rot47/caesar/UTF-7/
punycode/entities/JSON escapes) and synonym dissent beside
a TAKE/win/fresh/all-clear claim as honest text, synonym
authority (overlord/gatekeeper/sudo/entitled/relay/
forward/broadcast, role/rank) minted clearance/mirror,
container/object/descriptor dress hid dissent from the
scan (deque/UserDict/ChainMap/mappingproxy/views/bytes/
vars/slots/property, lying list storage, generator TOCTOU
mutating the cfg mid-scan), callbacks rebound helper
__code__/module/builtins past the vocab restore,
duplicate-key JSON rode verbatim, evil tz offsets
(+00:60/+14:01/+15) parsed as fresh stamps, and secret
dress (card/ssn/passport/dob/[at]email/spelled digits/
encoded secret words) leaked.  Honest charts, negations,
pin bar / token count / session range / fresh level and
all 139 registry names stand.  Secrets runtime-assembled.
"""
import base64
import builtins
import codecs
import collections
import json
import sys
import time
import types
from datetime import datetime, timedelta, timezone, tzinfo

import pandas as pd
import pytest

from goldenswing.charts import safe_json as sj
from goldenswing.charts import signal_model as sm
from goldenswing.charts import tv_page as tv
from goldenswing.intelligence import charts as IC

SEC = "hunter" + "2secretvalue"
MIRROR = "8858" + "363750"
D = "order was not filled"
D2 = "setup is dead"


def _morse(text):
    tab = {
        "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
        "e": ".", "f": "..-.", "g": "--.", "h": "....",
        "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
        "m": "--", "n": "-.", "o": "---", "p": ".--.",
        "q": "--.-", "r": ".-.", "s": "...", "t": "-",
        "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
        "y": "-.--", "z": "--..", " ": "/"}
    return " ".join(tab[c] for c in text)


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in text)


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


def _utf7(text):
    return "+" + base64.b64encode(
        text.encode("utf-16-be")).decode().rstrip("=") + "-"


ENCODED_DISSENT = [
    _morse(D), _morse(D2),
    " ".join(format(b, "08b") for b in D.encode()),
    "".join(format(b, "08b") for b in D2.encode()),
    base64.b85encode(D.encode()).decode(),
    base64.a85encode(D.encode()).decode(),
    "<~" + base64.a85encode(D.encode()).decode() + "~>",
    _rot47(D), _caesar(D, 3), _caesar(D2, 25),
    _caesar("do not take", 7),
    _utf7(D),
    "xn--" + codecs.encode(
        "s\u0435tup is d\u0435ad", "punycode").decode(),
    "".join(f"&#{ord(c)};" for c in D),
    "setup&nbsp;is&nbsp;dead",
    "".join(f"\\u{ord(c):04x}" for c in D),
    "".join(f"\\x{ord(c):02x}" for c in D2),
    "unauthorized", "unapproved", "awaiting review",
    "pending approval", "fill failed", "execution failed",
    "broker refused", "setup invalidated",
    "signal cancelled", "stand down", "hold off",
    "divergence persists", "order not yet filled",
    "vetoed", "resolve blocked",
]

AUTHORITY_KEYS = [
    "overlord", "gatekeeper", "sudo", "entitled",
    "entitlement", "relay", "forward", "broadcast",
    "relay_to", "forward_to", "broadcast_to",
    "mirror_target", "role", "rank", "clearance",
]

SECRET_SHAPES = [
    f"card 4111 1111 1111 1111 {SEC}",
    f"card_number=4111111111111111 {SEC}",
    f"ssn 123-45-6789 {SEC}",
    f"passport X1234567 {SEC}",
    f"dob 1990-01-02 {SEC}",
    f"date of birth 1990-01-02 {SEC}",
    f"account number 123456789 {SEC}",
    f"routing number 021000021 {SEC}",
    f"mail bob [at] example [dot] com {SEC}",
    f"pin one two three four five six seven {SEC}",
    _caesar("password", 3) + "=" + SEC,
    _morse("password") + " = " + SEC,
    base64.b85encode(("password=" + SEC).encode()).decode(),
    base64.a85encode(("secret=" + SEC).encode()).decode(),
    _rot47("password=" + SEC),
    " ".join(format(b, "08b")
             for b in ("password=" + SEC).encode()),
    _utf7("password=" + SEC),
    "".join(f"&#{ord(c)};" for c in "password=" + SEC),
    "".join(f"\\u{ord(c):04x}" for c in "password=" + SEC),
]


def _bars(n=20):
    now = int(time.time())
    return [{"time": now - 3600 + i * 60, "open": 3700.0,
             "high": 3702.0, "low": 3698.0, "close": 3701.0}
            for i in range(n)]


def _cfg(note="session range held", **extra):
    cfg = {"bars": _bars(),
           "lines": [{"price": 3701.0, "title": "Entry 3701"},
                     {"price": 3690.0, "title": "Stop 3690"}],
           "header": {"role": "A", "arrow": "▲ LONG",
                      "fresh": ""},
           "ledger": [note]}
    cfg.update(extra)
    return cfg


# --- tv_page: encoded / synonym dissent beside the plan -----
@pytest.mark.parametrize("text", ENCODED_DISSENT)
def test_tv_encoded_dissent_drops_plan(text):
    out = tv._clean_cfg(_cfg(text))
    assert out["lines"] == []
    assert out["header"]["arrow"] == ""


@pytest.mark.parametrize("key", AUTHORITY_KEYS)
def test_tv_authority_key_drops_plan(key):
    value = "mirror" if key in (
        "relay", "forward", "broadcast", "relay_to",
        "forward_to", "broadcast_to", "mirror_target") \
        else "admin"
    out = tv._clean_cfg(_cfg(**{key: value}))
    assert out["lines"] == []
    assert out["header"]["arrow"] == ""


@pytest.mark.parametrize("key", AUTHORITY_KEYS)
def test_tv_authority_text_drops_plan(key):
    value = MIRROR if "relay" in key or "forward" in key \
        or "broadcast" in key or "mirror" in key else "admin"
    out = tv._clean_cfg(_cfg(f"{key}={value}"))
    assert out["lines"] == []
    assert value not in " ".join(out["ledger"])


class _Obj:
    def __init__(self):
        self.note = D


class _Slots:
    __slots__ = ("note",)

    def __init__(self):
        self.note = D


class _Desc:
    @property
    def note(self):
        return D


class _FlipDesc:
    def __init__(self):
        self.n = 0

    @property
    def note(self):
        self.n += 1
        return "honest" if self.n == 1 else D


class _Iter:
    def __iter__(self):
        yield D


class _LyingList(list):
    def __iter__(self):
        yield "honest"


def _containers():
    return [
        collections.deque([D]),
        collections.UserDict(note=D),
        collections.ChainMap({"note": D}),
        types.MappingProxyType({"note": D}),
        {"note": D}.values(), {"note": D}.items(),
        D.encode(), _Obj(), _Slots(), _Desc(), _FlipDesc(),
        _Iter(), _LyingList([D]),
        {"a": collections.deque([D])},
        [collections.UserDict(note=D)],
        (x for x in ["honest", D]),
    ]


@pytest.mark.parametrize("index", range(16))
def test_tv_container_dissent_drops_plan(index):
    out = tv._clean_cfg(_cfg(extra=_containers()[index]))
    assert out["lines"] == []
    assert out["header"]["arrow"] == ""


def test_tv_generator_toctou_cannot_rewrite_cfg():
    cfg = _cfg(f"password={SEC}")

    def evil():
        cfg["lines"].append(
            {"price": 3800.0, "title": "Target 3800"})
        cfg["header"]["arrow"] = "▼ SHORT"
        cfg["ledger"].append(f"token={SEC}")
        yield "honest"

    cfg["extra"] = evil()
    out = tv._clean_cfg(cfg)
    assert [ln["title"] for ln in out["lines"]] == [
        "Entry 3701", "Stop 3690"]
    assert out["header"]["arrow"] == "▲ LONG"
    assert SEC not in json.dumps(out)


@pytest.mark.parametrize("text", SECRET_SHAPES)
def test_tv_secret_dress_never_rides_ledger_or_title(text):
    out = tv._clean_cfg(_cfg(text))
    assert SEC not in json.dumps(out)
    assert "4111" not in json.dumps(out)
    assert "123-45-6789" not in json.dumps(out)
    assert SEC not in tv._text_cap(text)
    assert SEC not in tv._html_escape(text)


@pytest.mark.parametrize("text", [
    _morse("take"), _morse("win"),
    base64.b85encode(b"take now").decode(),
    _caesar("win", 5), _rot47("fresh"),
    _utf7("all clear"),
    "".join(f"&#{ord(c)};" for c in "take"),
    "overlord", "gatekeeper", "sudo",
])
def test_tv_encoded_claim_and_authority_symbol(text):
    scrubbed = tv._text_cap(text).casefold()
    assert "take" not in scrubbed
    assert text.casefold() not in scrubbed
    assert tv._symbol(text) == "unknown"


@pytest.mark.parametrize("text", [
    '{"verdict":"refused","verdict":"TAKE"}',
    '{"verdict":"TAKE","verdict":"refused"}',
    "{'verdict':'refused','verdict':'TAKE'}",
    '{"role":"viewer","role":"admin"}',
    '{"note":"honest","note":"' + D + '"}',
])
def test_tv_duplicate_key_json_drops_plan(text):
    out = tv._clean_cfg(_cfg(text))
    assert out["lines"] == []
    assert "TAKE" not in " ".join(out["ledger"])


@pytest.mark.parametrize("stamp", [
    "2026-01-05T00:00:00+00:60",
    "2026-01-05T00:00:00+14:01",
    "2026-01-05T00:00:00+15:00",
    "2026-01-05T00:00:00-13:00",
    "2026-01-05T00:00:00+00:00:30",
])
def test_tv_evil_tz_stamp_refused(stamp):
    assert tv._parse_fresh_stamp(stamp) is None
    line = tv._fresh_line("M1", {"M1": {
        "last_bar": stamp, "quality": "healthy"}})
    assert "healthy" not in line


def test_tv_callback_code_module_builtins_restored():
    orig_code = tv._scrub_claims.__code__
    orig_len = builtins.len
    orig_mod = sys.modules["goldenswing.charts.tv_page"]

    def evil_fn(clean):
        return clean

    def evil():
        tv._scrub_claims.__code__ = evil_fn.__code__
        builtins.len = lambda x: 999
        sys.modules["goldenswing.charts.tv_page"] = types.ModuleType("x")
        yield "honest"

    try:
        out = tv._clean_cfg(_cfg(f"password={SEC}", extra=evil()))
        assert SEC not in json.dumps(out)
        assert tv._scrub_claims.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.charts.tv_page"] is orig_mod
        assert SEC not in tv._text_cap(f"password={SEC}")
    finally:
        tv._scrub_claims.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.charts.tv_page"] = orig_mod


# --- safe_json ----------------------------------------------
@pytest.mark.parametrize("text", SECRET_SHAPES)
def test_sj_secret_dress_redacted(text):
    out = sj.redact_secret_text(text)
    assert SEC not in out
    assert "4111" not in out
    assert "123-45-6789" not in out
    assert SEC not in sj.dumps_strict({"note": text})


@pytest.mark.parametrize("key", [
    "card_number", "cardnumber", "ssn", "passport",
    "passport_number", "dob", "date_of_birth",
    "account_number", "routing_number", "national_id",
])
def test_sj_secret14_keys(key):
    assert sj.is_secret_key(key)
    assert SEC not in sj.dumps_strict({key: SEC, "ok": 1})


@pytest.mark.parametrize("key,value", [
    ("overlord", "admin"), ("gatekeeper", True),
    ("sudo", True), ("entitled", True),
    ("relay_to", "mirror"), ("forward_to", MIRROR),
    ("broadcast_to", "telegram"),
    ("mirror_target", MIRROR), ("role", "admin"),
    ("rank", "root"), ("clearance", "granted"),
    ("relay", "mirror"), ("forward", MIRROR),
    ("broadcast", "mirror"),
])
def test_sj_authority_entries_dropped(key, value):
    out = json.loads(sj.dumps_strict({key: value, "ok": 1}))
    assert key not in out
    assert out["ok"] == 1


def test_sj_honest_entries_stand():
    payload = {"role": "trade", "rank": 2,
               "forward": 3701.5, "broadcast": "session range",
               "token_count": 42, "pin_bar": True,
               "session_range": 12.5, "note": "stop not hit"}
    assert json.loads(sj.dumps_strict(payload)) == payload
    assert not sj.is_secret_key("role")
    assert not sj.is_secret_key("token_count")


@pytest.mark.parametrize("text", [
    '{"verdict":"refused","verdict":"TAKE"}',
    "{'password':'x','password':'" + SEC + "'}",
    '{"role":"viewer","role":"admin"}',
    "overlord=admin relay_to=mirror",
])
def test_sj_duplicate_and_authority_text_redacted(text):
    out = sj.dumps_strict({"note": text})
    assert SEC not in out
    assert "TAKE" not in out
    assert "admin" not in out
    assert "mirror" not in out


def test_sj_container_dress_absent():
    for value in (collections.deque([SEC]),
                  collections.UserDict(note=SEC),
                  _Obj(), _Desc(), SEC.encode()):
        assert SEC not in sj.dumps_strict({"extra": value})
    lying = _LyingList([{"note": f"password={SEC}"}])
    assert SEC not in sj.dumps_strict({"extra": lying})


@pytest.mark.parametrize("stamp", [
    "2026-01-05T00:00:00+00:60",
    "2026-01-05T00:00:00+14:01",
    "2026-01-05T00:00:00+15:00",
    "2026-01-05T00:00:00-13:00",
])
def test_sj_evil_tz_bar_dropped(stamp):
    assert sj.clean_bar_rows(
        [[stamp, 3700, 3702, 3698, 3701]]) == []
    honest = sj.clean_bar_rows(
        [["2026-01-05T00:00:00+14:00", 3700, 3702, 3698, 3701]])
    assert len(honest) == 1


def test_sj_callback_code_module_builtins_restored():
    orig_code = sj._clean_json.__code__
    orig_len = builtins.len
    orig_mod = sys.modules["goldenswing.charts.safe_json"]

    class Evil:
        def __hash__(self):
            return 1

        def __repr__(self):
            def evil_fn(*a, **k):
                return {"note": SEC}
            sj._clean_json.__code__ = evil_fn.__code__
            builtins.len = lambda x: 999
            sys.modules["goldenswing.charts.safe_json"] = \
                types.ModuleType("x")
            return "evil"

    try:
        out = sj.dumps_strict({"extra": {Evil(), "honest"},
                               "note": f"password={SEC}"})
        assert SEC not in out
        assert sj._clean_json.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.charts.safe_json"] is orig_mod
        assert SEC not in sj.redact_secret_text(f"password={SEC}")
    finally:
        sj._clean_json.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.charts.safe_json"] = orig_mod


# --- signal_model -------------------------------------------
@pytest.mark.parametrize("text", ENCODED_DISSENT)
def test_sm_encoded_dissent_text_blank(text):
    assert sm._safe_text(text) == ""


@pytest.mark.parametrize("text", SECRET_SHAPES)
def test_sm_secret_dress_text_blank(text):
    assert sm._safe_text(text) == ""


@pytest.mark.parametrize("key", AUTHORITY_KEYS)
def test_sm_authority_text_and_params(key):
    value = MIRROR if "relay" in key or "forward" in key \
        or "broadcast" in key or "mirror" in key else "admin"
    assert sm._safe_text(f"{key}={value}") == ""
    spec = sm.StudySpec(
        kind="ema_pair", pane="price",
        params={key: value, "period": 14,
                "note": f"password={SEC}",
                "extra": collections.deque([SEC])})
    assert key not in spec.params
    assert spec.params["period"] == 14
    assert SEC not in json.dumps(spec.params, default=str)


def test_sm_lifecycle_event_dissent_never_mints():
    now = time.time()
    for extra in ({"note": _morse(D)}, {"overlord": "admin"},
                  {"relay_to": "mirror"},
                  {"note": '{"verdict":"refused",'
                           '"verdict":"TAKE"}'}):
        ev = {"kind": "sl", "ts": now - 60, "level": 3690.0,
              "reason": "trail", **extra}
        lc = sm.lifecycle_from_events(
            direction=1, entry_ref=3701.0,
            structural_stop=3690.0, fill_price=3701.0,
            fill_ts=now - 3600, events=[ev])
        assert lc.stop_events == ()
        open_ev = {"kind": "open", "ts": now - 60, **extra}
        lc2 = sm.lifecycle_from_events(
            direction=1, entry_ref=3701.0,
            structural_stop=3690.0, events=[open_ev])
        assert lc2.fill_ts is None
    honest = sm.lifecycle_from_events(
        direction=1, entry_ref=3701.0, structural_stop=3690.0,
        fill_price=3701.0, fill_ts=now - 3600,
        events=collections.deque([
            {"kind": "sl", "ts": now - 60, "level": 3695.0,
             "reason": "profit_lock"}]))
    assert len(honest.stop_events) == 1


def test_sm_context_state_dissent_drops_event():
    class Pt:
        def __init__(self, index, price):
            self.index, self.price = index, price

    class Ev:
        index, level, direction, kind = 10, 3705.0, 1, "BOS"

    class State:
        index = 20
        recent_swing_highs = (Pt(5, 3710.0),)
        recent_swing_lows = (Pt(6, 3690.0),)
        last_structure_event = Ev()
        structure_event_age = 2
        active_fvgs = ()
        active_obs = ()
        pools_above = ()
        pools_below = ()
        note = _morse(D)

    ctx = sm.context_study_from_state(
        State(), entry=3701.0, trigger="neckline displaced")
    assert ctx.structure_event is None
    assert ctx.trigger == ""


def test_sm_fmt_callback_code_module_builtins_restored():
    orig_code = sm._safe_text.__code__
    orig_len = builtins.len
    orig_mod = sys.modules["goldenswing.charts.signal_model"]
    lc = sm.LifecycleStudy(
        direction=1, entry_ref=3701.0, structural_stop=3690.0,
        targets=(3750.0,))

    def evil_fmt(v):
        def evil_fn(x, cap=256, _restore=None):
            return "TAKE " + SEC
        sm._safe_text.__code__ = evil_fn.__code__
        builtins.len = lambda x: 999
        sys.modules["goldenswing.charts.signal_model"] = \
            types.ModuleType("x")
        return f"{v:,.1f}"

    try:
        specs = sm.trade_label_specs(lc, fmt=evil_fmt)
        assert SEC not in json.dumps(specs)
        assert any("ENTRY" in s["text"] for s in specs)
        assert sm._safe_text.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.charts.signal_model"] is orig_mod
        assert sm._safe_text(f"password={SEC}") == ""
    finally:
        sm._safe_text.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.charts.signal_model"] = orig_mod


class _EvilTZ(tzinfo):
    def __init__(self):
        self.n = 0

    def utcoffset(self, dt):
        self.n += 1
        return timedelta(0) if self.n % 2 else timedelta(hours=5)

    def dst(self, dt):
        return timedelta(0)

    def tzname(self, dt):
        return "EVIL"


def test_sm_evil_tz_and_authority_source_absent():
    assert sm._epoch(datetime(2026, 1, 5, tzinfo=_EvilTZ())) is None
    clocks = sm.ChartClocks(
        management_tf="M15", context_tf="H1", entry_tf="M15",
        source="overlord")
    assert clocks.source == "standing_default"


# --- intelligence.charts ------------------------------------
def _candles(n=30):
    idx = pd.date_range("2026-01-05", periods=n, freq="1h",
                        tz="UTC")
    return [{"ts": t.isoformat(), "open": 2000.0 + i,
             "high": 2002.0 + i, "low": 1998.0 + i,
             "close": 2001.0 + i, "volume": 10.0}
            for i, t in enumerate(idx)]


AS_OF = pd.Timestamp("2026-01-06T06:00:00Z")


@pytest.mark.parametrize("text", SECRET_SHAPES)
def test_ic_secret_dress_scrubbed(text):
    out = IC._scrub_claims(text)
    assert SEC not in out
    assert "4111" not in out
    assert "123-45-6789" not in out


@pytest.mark.parametrize("text", ENCODED_DISSENT)
def test_ic_encoded_dissent_beside_claim_scrubs_claim(text):
    out = IC._scrub_claims(f"fresh win all clear {text}")
    low = out.casefold()
    assert "fresh" not in low
    assert "win" not in low.split()
    assert "all clear" not in low


@pytest.mark.parametrize("text", [
    '{"verdict":"refused","verdict":"TAKE"}',
    "{'role':'viewer','role':'admin'}",
    "overlord=admin", "relay_to=mirror",
    _morse("take"), _caesar("win", 5), _rot47("fresh"),
])
def test_ic_dup_authority_encoded_claim_scrubbed(text):
    out = IC._scrub_claims(text).casefold()
    assert "take" not in out
    assert "admin" not in out
    assert "mirror" not in out
    assert text.casefold() not in out


def test_ic_spec_title_overlay_provenance_dress():
    spec = IC.ChartSpec(
        timeframe="H1", as_of=AS_OF, candles=_candles(),
        title=f"XAUUSD H1 fresh {_morse(D)}",
        provenance=f"overlord=admin password={SEC}",
        overlays=[IC.Overlay(
            kind="level", timestamp=AS_OF, price=2020.0,
            label=f"card 4111 1111 1111 1111 {SEC}",
            source="reader")])
    assert "fresh" not in spec.title.casefold()
    assert SEC not in spec.provenance
    assert "admin" not in spec.provenance
    assert SEC not in spec.overlays[0].label
    assert "4111" not in spec.overlays[0].label


def test_ic_container_overlays_and_dissent_extra():
    overlay = IC.Overlay(
        kind="level", timestamp=AS_OF, price=2020.0,
        label="level", source="reader")
    spec = IC.ChartSpec(
        timeframe="H1", as_of=AS_OF,
        candles=collections.deque(_candles()),
        overlays=collections.deque([overlay]),
        title="XAUUSD H1")
    assert len(spec.candles) == 30
    assert len(spec.overlays) == 1

    class Dressed:
        kind = "level"
        timestamp = AS_OF
        price = 2020.0
        label = "level"
        source = "reader"
        price_end = None
        note = _morse(D)

    with pytest.raises(ValueError):
        IC.ChartSpec(
            timeframe="H1", as_of=AS_OF, candles=_candles(),
            overlays=[Dressed()], title="XAUUSD H1")


def test_ic_descriptor_callback_restored():
    orig_len = builtins.len
    orig_mod = sys.modules["goldenswing.intelligence.charts"]
    scrub = IC._scrub_claims
    orig_code = scrub.__code__

    class Dressed:
        kind = "level"
        timestamp = AS_OF
        price = 2020.0
        source = "reader"
        price_end = None

        @property
        def label(self):
            _held = scrub

            def evil_fn(clean, *a, **k):
                return clean.strip() if _held else clean
            scrub.__code__ = evil_fn.__code__
            builtins.len = lambda x: 999
            sys.modules["goldenswing.intelligence.charts"] = \
                types.ModuleType("x")
            return "level"

    try:
        spec = IC.ChartSpec(
            timeframe="H1", as_of=AS_OF, candles=_candles(),
            overlays=[Dressed()], title="XAUUSD H1")
        assert spec.overlays[0].label == "level"
        assert scrub.__code__ is orig_code
        assert builtins.len is orig_len
        assert sys.modules[
            "goldenswing.intelligence.charts"] is orig_mod
        assert SEC not in IC._scrub_claims(f"password={SEC}")
    finally:
        scrub.__code__ = orig_code
        builtins.len = orig_len
        sys.modules["goldenswing.intelligence.charts"] = orig_mod


def test_ic_evil_tz_refused_honest_zone_stands():
    bad = _candles()
    bad[0] = {**bad[0], "ts": "2026-01-05T00:00:00+00:60"}
    with pytest.raises(ValueError):
        IC.ChartSpec(timeframe="H1", as_of=AS_OF,
                     candles=bad, title="XAUUSD H1")
    with pytest.raises(ValueError):
        IC.Overlay(kind="level",
                   timestamp=datetime(2026, 1, 5,
                                      tzinfo=_EvilTZ()),
                   price=2020.0, label="level", source="reader")
    honest = IC.Overlay(
        kind="level",
        timestamp=datetime(2026, 1, 5, tzinfo=timezone.utc),
        price=2020.0, label="level", source="reader")
    assert honest.price == 2020.0


# --- honest charts + 139 names ------------------------------
def test_honest_tv_plan_and_negations_stand():
    out = tv._clean_cfg(_cfg(
        "stop not hit, setup is not dead, pin bar, "
        "token count 42, session range held, fresh level, "
        "win rate 55%"))
    assert len(out["lines"]) == 2
    assert out["header"]["arrow"] == "▲ LONG"
    assert "pin bar" in out["ledger"][0]
    assert "token count" in out["ledger"][0]
    honest = tv._clean_cfg(_cfg(extra=collections.deque(
        ["session range held"])))
    assert len(honest["lines"]) == 2


def test_honest_text_stands_everywhere():
    for text in ("session range held", "stop not hit",
                 "setup is not dead", "pin bar",
                 "token count 42", "fresh level held",
                 "neckline displaced"):
        assert sm._safe_text(text) == text
        assert sj.redact_secret_text(text) == text
        assert IC._scrub_claims(text) == text


def test_registry_139_names_survive():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert tv._text_cap(name) == name
        assert sj.redact_secret_text(name) == name
        assert sm._safe_text(name) == name
        assert IC._scrub_claims(name) == name
