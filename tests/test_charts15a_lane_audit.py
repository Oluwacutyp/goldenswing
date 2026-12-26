"""Charts round15 slice A: engine/tiles/structure/studies/_mpl.

Chunked encoded dissent (b64/hex/b32/b32hex split by seams
_ . / : ; |), NATO alfa/whisky (+affixed twins), separated
braille, forged authority twins official_/verified_/genuine_/
actual_ + connected/healthy/ok/filled/confirmed/demo/TAKE/
win/fresh (agreeing mints nothing, dissenting refuses/
demotes), container stored dissent deque/mappingproxy/
ChainMap shadowed, callback/descriptor tamper restored,
bare pass./pwd| and pass_rate=<secret> redacted while honest
pass_rate=0.87/pwd_index=3 preserved, exact hairs (1.4999R
never 1.50R, floor hairs).  Secrets runtime-assembled only.
Registry 139 names and thresholds preserved.
"""
import base64
from collections import ChainMap, deque
from types import MappingProxyType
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
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo", "foxtrot",
     "golf", "hotel", "india", "juliett", "kilo", "lima",
     "mike", "november", "oscar", "papa", "quebec", "romeo",
     "sierra", "tango", "uniform", "victor", "whisky",
     "xray", "yankee", "zulu"]))
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _chunk(enc, sep, width=4):
    return sep.join(enc[i:i + width]
                    for i in range(0, len(enc), width))


def _encoded(phrase):
    raw = phrase.encode()
    return {
        "b64": base64.b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


def _nato(phrase, sep=" "):
    return sep.join(_NATO[c] for c in phrase if c.isalpha())


def _braille(phrase, sep=""):
    return sep.join(_BRAILLE[c] for c in phrase if c.isalpha())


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


# ------------------------------------------------ chunked dissent
@pytest.mark.parametrize("sep", ["_", ".", "/", ":", ";", "|"])
@pytest.mark.parametrize("enc_name",
                         ["b64", "hex", "b32", "b32hex"])
@pytest.mark.parametrize("phrase",
                         ["do not take", "feed frozen",
                          "shadow only"])
def test_chunked_encoded_dissent_never_rides(enc_name, sep,
                                            phrase):
    encoded = _chunk(_encoded(phrase)[enc_name], sep)
    for claim in ("TAKE", "win", "fresh"):
        shape = f"{claim} {encoded}"
        for out in _outs(shape):
            assert encoded not in out, (shape, out)
            assert claim not in out, (shape, out)
    assert _mpl.dissent14(encoded)
    assert _mpl.dissent15({"note": encoded})
    assert E._signal_snapshot(
        signal(factors=[encoded]))._dissent12
    assert E._state_snapshot(
        state(note=encoded))._dissent12
    assert ST.study_series(
        frame(), "bollinger",
        {"period": 5, "note": encoded}) is None


def test_chunked_widths_and_secret_label():
    for width in (2, 3, 5, 8):
        encoded = _chunk(
            _encoded("stale bars")["b64"], "_", width)
        assert _mpl.dissent14(encoded), encoded
    # chunked secret label beside its value
    encoded = _chunk(_encoded("password")["b64"], ".")
    for out in _outs(f"{encoded} {SECRET}"):
        assert SECRET not in out, out
    assert _mpl.dissent14(f"{encoded} {SECRET}")


# ------------------------------------------------ NATO / braille
@pytest.mark.parametrize("sep", [" ", "-", "_", "."])
def test_nato_alfa_whisky_dissent(sep):
    for phrase in ("do not take", "shadow only",
                   "feed frozen", "whisky alfa"):
        encoded = _nato(phrase, sep) if phrase != "whisky alfa" \
            else _nato("shadowonly", sep)
        shape = f"TAKE {encoded}"
        for out in _outs(shape):
            assert encoded not in out, (shape, out)
            assert "TAKE" not in out, (shape, out)
        assert _mpl.dissent14(encoded), encoded
        assert E._signal_snapshot(
            signal(factors=[encoded]))._dissent12


def test_nato_affixed_twins():
    for name in ("alfa_hot_scalp", "whisky_hot_scalp",
                 "whiskey_hot_scalp", "alpha_hot_scalp",
                 "hot_scalp_alfa", "hot_scalp_whisky",
                 "alfa_connected", "whisky_fresh",
                 "official_connected_alfa"):
        assert _mpl.dissent14({name: False}), name
        assert E._signal_snapshot(
            signal(**{name: False}))._dissent12, name
    # honest alfa/whisky prose / new shape stands
    for honest in ("alfa breakout", "whisky reclaim",
                   "session london", "delta hedge"):
        assert not _mpl.dissent14({"note": honest}), honest


@pytest.mark.parametrize("sep", ["", " ", ".", "-", "/",
                                 "|", ":", ";", "_"])
def test_separated_braille_dissent(sep):
    for phrase in ("do not take", "shadow only",
                   "feed frozen"):
        encoded = _braille(phrase, sep)
        shape = f"fresh {encoded}"
        for out in _outs(shape):
            assert encoded not in out, (shape, out)
            assert "fresh" not in out, (shape, out)
        assert _mpl.dissent14(encoded), (sep, phrase)
        assert _mpl.dissent14({"note": encoded})
    assert E._signal_snapshot(signal(
        factors=[_braille("do not take", ".")]))._dissent12


# ------------------------------------------------ forged authority
_FORGED_AGREE = [
    {"official_connected": True},
    {"verified_healthy": "healthy"},
    {"genuine_ok": True}, {"actual_filled": True},
    {"official_confirmed": True}, {"verified_demo": True},
    {"official_take": True}, {"official_win": True},
    {"verified_fresh": True}, {"connected": True},
    {"healthy": True}, {"ok": True}, {"confirmed": True},
    {"demo": True}, {"genuine_connected": "online"},
]
_FORGED_DISSENT = [
    {"official_connected": False},
    {"verified_healthy": "down"}, {"genuine_ok": False},
    {"actual_filled": "unfilled"},
    {"official_confirmed": "pending"},
    {"verified_demo": "live"}, {"official_take": "refused"},
    {"official_win": False}, {"verified_fresh": "stale"},
    {"genuine_win": "loss"}, {"actual_fresh": False},
    {"connected": False}, {"healthy": False},
    {"ok": False}, {"confirmed": False}, {"demo": False},
    {"filled": False}, {"official_connected": 0},
    {"official_connected": "disconnected"},
    {"actual_demo": "real"}, {"genuine_healthy": "unhealthy"},
]


@pytest.mark.parametrize("extra", _FORGED_AGREE)
def test_forged_agreeing_mints_nothing(extra):
    # agreeing twin: no dissent, honest claim stands on its own
    assert not _mpl.dissent14(extra), extra
    assert not E._signal_snapshot(
        signal(**extra))._dissent12, extra
    assert not E._state_snapshot(state(**extra))._dissent12


@pytest.mark.parametrize("extra", _FORGED_DISSENT)
def test_forged_dissenting_refuses(extra):
    assert _mpl.dissent14(extra), extra
    assert E._signal_snapshot(
        signal(**extra))._dissent12, extra
    assert E._state_snapshot(state(**extra))._dissent12, extra
    assert ST.study_series(
        frame(), "bollinger", {"period": 5, **extra}) is None
    f = frame()
    f.attrs.update(extra)
    assert ST.study_series(f, "bollinger", {"period": 5}) is None
    with pytest.raises(ValueError):
        S.swing_points(f)


def test_forged_text_and_columns():
    for shape in ("official_connected=false TAKE",
                  "verified_healthy=down win",
                  "genuine_ok: false fresh",
                  "actual_filled=unfilled",
                  "official_take=refused",
                  "connected=false", "demo=live"):
        assert _mpl.dissent14(shape), shape
        for out in _outs(shape):
            assert "TAKE" not in out, (shape, out)
            assert "false" not in out, (shape, out)
            assert "down" not in out, (shape, out)
    # agreeing assignment text is scrubbed, mints nothing
    for shape in ("official_connected=true",
                  "verified_healthy=healthy",
                  "official_take=true"):
        for out in _outs(shape):
            assert "official" not in out, (shape, out)
            assert "verified" not in out, (shape, out)
            assert "true" not in out, (shape, out)
    for col in ("official_connected", "verified_healthy",
                "genuine_ok", "actual_filled", "connected",
                "healthy", "confirmed", "demo",
                "official_take", "official_fresh"):
        f = frame()
        f[col] = 1.0
        assert ST.study_series(
            f, "bollinger", {"period": 5}) is None, col
        with pytest.raises(ValueError):
            S.swing_points(f)


# ------------------------------------------------ containers
def test_container_stored_dissent_shadowed():
    encoded = _chunk(_encoded("do not take")["b64"], "_")
    shapes = [
        deque([encoded]),
        MappingProxyType({"note": encoded}),
        ChainMap({"note": "session london"},
                 {"note": encoded}),
        ChainMap({"official_connected": True},
                 {"official_connected": False}),
        ChainMap({"official_connected": False},
                 {"official_connected": True}),
        {"note": deque([encoded])},
        deque([MappingProxyType({"note": encoded})]),
        MappingProxyType({"note": deque([encoded])}),
        ChainMap({}, {"note": _braille("shadow only", ".")}),
        {"note": ChainMap({"x": 1}, {"y": _nato("do not take")})},
    ]
    for shape in shapes:
        assert _mpl.dissent14(shape), shape
    assert E._signal_snapshot(
        signal(factors=deque([encoded])))._dissent12
    assert E._signal_snapshot(signal(
        factors=ChainMap({"note": encoded}, {})))._dissent12
    assert E._state_snapshot(state(
        note=MappingProxyType({"note": encoded})))._dissent12
    # study params in container dress refuse, not default
    for params in (ChainMap({"period": 5, "note": encoded}, {}),
                   MappingProxyType(
                       {"period": 5, "note": encoded}),
                   ChainMap({"period": 5},
                            {"official_connected": False})):
        assert ST.study_series(
            frame(), "bollinger", params) is None, params
    # honest containers stand
    assert not _mpl.dissent14(deque(["session london"]))
    assert not _mpl.dissent14(
        ChainMap({"note": "session london"}, {}))
    assert not _mpl.dissent14(
        MappingProxyType({"official_connected": True}))


# ------------------------------------------------ pass / pwd dress
def test_bare_pass_pwd_redacted_honest_preserved():
    for shape in (f"pass.{SECRET}", f"pass. {SECRET}",
                  f"pwd|{SECRET}", f"pass|{SECRET}",
                  f"pass:{SECRET}", f"pass/{SECRET}",
                  f"pwd;{SECRET}", f"pass_rate={SECRET}",
                  f"pass_rate: {SECRET}",
                  f"pwd_index={SECRET}", f"pass {SECRET}",
                  f"pwd={SECRET}"):
        for out in _outs(shape):
            assert SECRET not in out, (shape, out)
        assert _mpl.dissent14(shape), shape
    for key in ("pass", "pwd", "pass_rate", "pwd_index"):
        assert _mpl.dissent14({key: SECRET}), key
    for honest in ("pass_rate=0.87", "pwd_index=3",
                   "pass_count=4", "pass_rate=87%",
                   "pass_rate=0.87 pwd_index=3"):
        for out in _outs(honest):
            assert honest.split()[0] in out, (honest, out)
        assert not _mpl.dissent14(honest), honest
    assert not _mpl.dissent14({"pass_rate": 0.87})
    assert not _mpl.dissent14({"pwd_index": 3})
    assert not E._signal_snapshot(
        signal(pass_rate=0.87, pwd_index=3))._dissent12


# ------------------------------------------------ tamper restore
def test_callback_descriptor_tamper_restored():
    saved_e = {k: getattr(E, k) for k in
               ("_text", "_scrub10", "_dissent12")}
    saved_mpl = {k: getattr(_mpl, k) for k in
                 ("dissent14", "dissent15", "scrub14",
                  "scrub15", "scrub_claim_secret_text",
                  "twin_column12", "re", "base64")}
    saved_t, saved_s = T._text, S._text
    encoded = _chunk(_encoded("do not take")["hex"], "|")

    def _poison():
        E._text = lambda x, cap=256: str(x)[:cap]
        E._dissent12 = lambda *a, **k: False
        _mpl.dissent14 = lambda *a, **k: False
        _mpl.dissent15 = lambda *a, **k: False
        _mpl.scrub14 = lambda x: x
        _mpl.scrub15 = lambda x: x
        _mpl.scrub_claim_secret_text = lambda x: x
        _mpl.twin_column12 = lambda x: False
        T._text = lambda x, cap=256: str(x)[:cap]
        S._text = lambda x, cap=64: str(x)[:cap]

    class Desc:
        def __get__(self, obj, objtype=None):
            _poison()
            return "hot_scalp"

    class Evil:
        direction = 1
        invalidation = 2000.0
        targets = (2030.0,)
        entry_zone = None
        score = 50
        factors = (f"TAKE {encoded}",)
        atr = 5.0
        is_golden = False
        kind = Desc()

        @property
        def entry_ref(self):
            _poison()
            return 2010.0

    try:
        try:
            png = E._render_mpl(frame(), state(), Evil())
        except Exception as exc:  # noqa: BLE001 -- fail-closed
            assert SECRET not in str(exc)
        else:
            assert png[:8] == b"\x89PNG\r\n\x1a\n"
        assert E._text is saved_e["_text"]
        assert _mpl.dissent14 is saved_mpl["dissent14"]
        assert _mpl.dissent15 is saved_mpl["dissent15"]
        assert T._text is saved_t
        assert S._text is saved_s
        for out in _outs(f"TAKE {encoded}"):
            assert encoded not in out, out
        assert _mpl.dissent14({"official_connected": False})
        honest = E._render_mpl(frame(), state(), signal())
        assert honest[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        for k, v in saved_e.items():
            setattr(E, k, v)
        for k, v in saved_mpl.items():
            setattr(_mpl, k, v)
        T._text, S._text = saved_t, saved_s


def test_vocab_rebinding_cannot_empty_round15():
    names = [k for k in vars(_mpl) if k.endswith("15")]
    assert names
    saved = {k: getattr(_mpl, k) for k in names}
    try:
        for k in names:
            v = saved[k]
            if isinstance(v, (frozenset, tuple, dict)):
                setattr(_mpl, k, type(v)())
        assert _mpl.dissent14(
            _chunk(_encoded("do not take")["b64"], "_"))
        assert _mpl.dissent14(_nato("shadow only"))
        assert _mpl.dissent14(_braille("feed frozen", "."))
        assert _mpl.dissent14({"official_connected": False})
        assert SECRET not in _mpl.scrub_claim_secret_text(
            f"pass.{SECRET}")
        assert "pass_rate=0.87" in \
            _mpl.scrub_claim_secret_text("pass_rate=0.87")
    finally:
        for k, v in saved.items():
            setattr(_mpl, k, v)


# ------------------------------------------------ exact hairs
def test_exact_hairs_never_dress_as_floor():
    for v, digits, floor in (
            (1.4999, 2, "1.50"), (1.4999, 1, "1.5"),
            (1.49999, 2, "1.50"), (0.9999, 2, "1.00"),
            (0.9996, 3, "1.000"), (2.4999, 2, "2.50"),
            (99.96, 0, "100"), (99.996, 1, "100.0"),
            (-1.4999, 2, "-1.50")):
        out = E._boundary_fmt(v, digits)
        assert out != floor, (v, digits, out)
        assert abs(float(out) - v) < 0.01, (v, out)
    assert E._boundary_fmt(1.5, 2) == "1.50"
    assert E._boundary_fmt(1.5, 1) == "1.5"
    assert E._boundary_fmt(2.0, 2) == "2.00"
    for shape in ("target 1.4999R", "1.4999R"):
        assert "1.4999R" in E._text(shape, 512)
        assert "1.50R" not in E._text(shape, 512)
    assert "1.50R" not in E._text("PASS 1.4999R", 512)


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
