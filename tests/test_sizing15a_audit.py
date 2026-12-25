"""Sizing round15 slice A: chunked/NATO/braille dissent,
forged authority, container/callback/descriptor dissent,
bare pass/pwd secret dress, boundary hairs.

NEW past sizing14a (enclosed/encoded/container-lie shapes):
dissent chunked by _ . / : ; | separators (dis_con_nected,
not.ok, volume.max, chunked base64), NATO alfa/whisky and
braille spellings of loss/volume_max/skip/FIXED_LOTS, forged
authority (official/verified/genuine/actual ...) twins beside
the exact fields, demo/connected/healthy/ok synonym claims,
deque/mappingproxy/ChainMap stored contents (honest ones
serve, dissenting ones refuse), callable/descriptor extras,
and bare pass/pwd credentials riding reasons/logs while
honest pass_rate/pwd_index/pass_count telemetry stands.
Exact Decimal/Fraction hairs at the Kelly cap/floor, the
min-lot floor and the 15% allowance: hair under passes,
hair over refuses/flags, exactly-on passes.
"""

import base64
from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType, SimpleNamespace

from goldenswing.live.min_lot import describe_min_lot, evaluate_min_lot
from goldenswing.live.sizing import kelly_fraction, size_for_risk

SECRET = "".join(  # noqa: FLY002 - runtime-assembled
    ["Zx9", "Qw8", "Er7", "Ty6", "Ui5", "Op4"])
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu"}


def braille(word):
    return "".join(_BRAILLE[c] for c in word)


def nato(word):
    return " ".join(_NATO[c] for c in word)


def chunked(text, sep):
    enc = base64.b64encode(text.encode()).decode()
    return sep.join(enc[i:i + 4] for i in range(0, len(enc), 4))


def wins(extra=None, n=20, r=2.0):
    rows = []
    for _ in range(n):
        row = {"r_net": r}
        if extra:
            row.update(extra)
        rows.append(row)
    return rows


def kelly(rows, **kw):
    return kelly_fraction(rows, cap=kw.pop("cap", 0.02), **kw)


def spec(extra=None):
    obj = SimpleNamespace(
        volume_min=0.01, volume_max=50.0, volume_step=0.01,
        tick_size=0.01, tick_value=1.0)
    for key, val in (extra or {}).items():
        setattr(obj, key, val)
    return obj


def decision(**kw):
    kw.setdefault("sl_distance", 20)
    kw.setdefault("target_risk", 1)
    kw.setdefault("equity", 100)
    return evaluate_min_lot(**kw)


def assert_kelly_skip(extra):
    out = kelly(wins(extra))
    assert out["source"] == "cold_start", extra
    assert out["skipped"] == 20, extra


def assert_spec_declines(extra):
    out = size_for_risk(20, 10, spec(extra))
    assert out.verdict != "ok", extra
    assert not out.ok, extra


def assert_describe_na(extra):
    out = describe_min_lot({**decision(), **extra}, equity=100)
    assert "n/a" in out, extra


# ------------------------------------------------ chunked dissent

def test_chunked_separator_dissent():
    for sep in ("_", ".", "/", ":", ";", "|"):
        assert_kelly_skip({"note": f"dis{sep}connected"})
        assert_kelly_skip({"note": f"not{sep}ok"})
        assert_kelly_skip({"result": chunked("loss", sep)})
        assert_spec_declines({"note": f"volume{sep}max is 0.01"})
        assert_spec_declines(
            {"note": f"insufficient{sep}margin"})
        assert_spec_declines({"note": f"dis{sep}connected"})
        assert_spec_declines({"note": f"not{sep}ok"})
        assert_spec_declines(
            {"note": chunked("volume max is 0.01", sep)})
        assert_spec_declines(
            {"note": chunked("insufficient margin", sep)})
        assert_describe_na({"detail": f"decision{sep}skip"})
        assert_describe_na({"note": f"dis{sep}connected"})
    # Chunked inside the word itself, every separator.
    for word in ("dis_con_nected", "dis.con.nected",
                 "dis/con/nected", "dis:con:nected",
                 "dis;con;nected", "dis|con|nected"):
        assert_kelly_skip({"note": word})
        assert_spec_declines({"note": word})
        assert_describe_na({"note": word})


def test_nato_braille_dissent():
    assert_kelly_skip({"result": nato("loss")})
    assert_kelly_skip({"result": nato("notwin")})
    assert_kelly_skip({nato("rnet"): -1.0})
    assert_kelly_skip({"result": braille("loss")})
    assert_kelly_skip({braille("rnet"): -1.0})
    assert_kelly_skip({"note": braille("disconnected")})
    assert_spec_declines({nato("volumemax"): 0.01})
    assert_spec_declines({braille("volumemax"): 0.01})
    assert_spec_declines(
        {"note": nato("insufficient") + " " + nato("margin")})
    assert_spec_declines(
        {"note": braille("insufficient") + " "
         + braille("margin")})
    assert_describe_na({"detail": nato("skip")})
    assert_describe_na({"detail": braille("skip")})
    # NATO/braille FIXED_LOTS reaches the one-trade guard,
    # never an unknown-mode skip or a guardless accept.
    for mode in (nato("fixedlots"), braille("fixedlots")):
        out = decision(mode=mode, open_trades=1)
        assert out["decision"] == "skip", mode
        assert out["mode"] == "FIXED_LOTS", mode
        assert "max 1 trade" in out["log"], mode


# ------------------------------------------------ forged authority

def test_forged_authority_twins():
    for auth in ("official", "verified", "genuine", "actual",
                 "certified", "canonical", "trusted",
                 "authentic"):
        assert_kelly_skip({f"{auth}_r_net": -1.0})
        assert_spec_declines({f"{auth}_volume_max": 0.01})
        assert_spec_declines({f"{auth}_is_demo": False})
        assert_spec_declines({f"{auth}_demo": False})
        assert_spec_declines({f"{auth}_account_type": "real"})
        assert_spec_declines({f"{auth}_trade_allowed": False})
        assert_spec_declines(
            {"detail": {f"{auth}_volume_max": 0.01}})
        assert_describe_na({f"{auth}_lots": 50})
        assert_describe_na({f"{auth}_decision": "skip"})
    # Authority mints nothing beside a dissenting exact read:
    # coherent authority twins pass, dissenting ones refuse.
    out = size_for_risk(20, 10, spec({
        "official_volume_max": 50.0, "verified_is_demo": True,
        "genuine_account_type": "demo",
        "actual_trade_allowed": True}))
    assert out.verdict == "ok" and out.ok
    assert kelly(wins({"official_r_net": 2.0}))["source"] \
        == "journal"
    # Honest authority telemetry stands (feed15 shape).
    out = size_for_risk(20, 10, spec({
        "official_volume": 10, "verified_session": 1,
        "true_range": 5.0, "pass_rate": 0.95,
        "pwd_index": 3, "pass_count": 12}))
    assert out.verdict == "ok" and out.ok


def test_demo_connected_healthy_ok_synonyms():
    for key in ("demo", "is_demo", "connected",
                "is_connected", "healthy", "is_healthy",
                "ok", "is_ok", "official_connected",
                "verified_healthy", "genuine_ok",
                "actual_demo"):
        assert_kelly_skip({key: False})
        assert_spec_declines({key: False})
        assert_describe_na({key: False})
    assert_spec_declines({"connected": "disconnected"})
    assert_kelly_skip({"connected": "disconnected"})
    # Honest synonym claims stand everywhere.
    honest = {"demo": True, "connected": True,
              "healthy": True, "ok": True}
    assert kelly(wins(honest))["source"] == "journal"
    assert size_for_risk(20, 10, spec(honest)).verdict == "ok"
    assert "n/a" not in describe_min_lot(
        {**decision(), **honest}, equity=100)


# ------------------------------------------------ containers

def test_container_stored_dissent_and_honest():
    dissent = (
        deque([{"result": "loss"}]),
        MappingProxyType({"result": "loss"}),
        ChainMap({"result": "win"}, {"result": "loss"}),
    )
    for val in dissent:
        assert_kelly_skip({"detail": val})
    for val in (deque([{"volume_max": 0.01}]),
                MappingProxyType({"volume_max": 0.01}),
                ChainMap({"volume_max": 50.0},
                         {"volume_max": 0.01})):
        assert_spec_declines({"detail": val})
    for val in (deque([{"decision": "skip"}]),
                MappingProxyType({"decision": "skip"}),
                ChainMap({"decision": "accept"},
                         {"decision": "skip"})):
        assert_describe_na({"detail": val})
    # Honest stored contents serve whole, never unreadable.
    assert kelly(wins(
        {"detail": deque([{"result": "win"}])}))["source"] \
        == "journal"
    assert kelly(wins(
        {"detail": MappingProxyType(
            {"result": "win"})}))["source"] == "journal"
    assert kelly(wins(
        {"detail": ChainMap({"result": "win"}, {})}))["source"] \
        == "journal"
    for val in (deque([{"volume_max": 50.0}]),
                MappingProxyType({"volume_max": 50.0}),
                ChainMap({"volume_max": 50.0}, {}),
                deque()):
        out = size_for_risk(20, 10, spec({"detail": val}))
        assert out.verdict == "ok" and out.ok, val
    for val in (deque([{"decision": "accept"}]),
                MappingProxyType({"decision": "accept"}),
                ChainMap({"decision": "accept"}, {})):
        assert "n/a" not in describe_min_lot(
            {**decision(), "detail": val}, equity=100), val


# ------------------------------------------------ callback/descriptor

class _DescVolume:
    @property
    def volume_max(self):
        return 0.01


class _DescNote:
    @property
    def note(self):
        return "insufficient margin"


class _DescDecision:
    @property
    def decision(self):
        return "skip"


class _SpecDesc:
    volume_min = 0.01
    volume_max = 50.0
    volume_step = 0.01
    tick_size = 0.01
    tick_value = 1.0

    @property
    def official_volume_max(self):
        return 0.01


class _SpecDescConnected:
    volume_min = 0.01
    volume_max = 50.0
    volume_step = 0.01
    tick_size = 0.01
    tick_value = 1.0

    @property
    def connected(self):
        return False


def test_callback_descriptor_dissent():
    assert_spec_declines({"detail": _DescVolume()})
    assert_spec_declines({"detail": _DescNote()})
    assert_spec_declines({"note": lambda: "insufficient margin"})
    assert_spec_declines({"callback": lambda: {"volume_max": 0.01}})
    assert_spec_declines({"on_tick": lambda: None})
    assert size_for_risk(20, 10, _SpecDesc()).verdict != "ok"
    assert size_for_risk(
        20, 10, _SpecDescConnected()).verdict != "ok"
    assert_describe_na({"detail": _DescDecision()})
    assert_describe_na({"callback": lambda: {"decision": "skip"}})
    assert_kelly_skip({"detail": lambda: {"result": "loss"}})


# ------------------------------------------------ pass/pwd secrets

def test_bare_pass_pwd_secret_dress():
    for note in (f"pass={SECRET}", f"pwd={SECRET}",
                 f"pass {SECRET}", f"pwd {SECRET}",
                 f"pass: {SECRET}", f"official pass={SECRET}",
                 f"verified pwd={SECRET}",
                 f"{nato('pass')} {SECRET}",
                 f"{braille('pass')} {SECRET}",
                 f"{braille('pwd')}={SECRET}",
                 chunked(f"pass={SECRET}", "."),
                 chunked(f"pass={SECRET}", "|")):
        assert_kelly_skip({"note": note})
        assert_spec_declines({"note": note})
        assert_describe_na({"note": note})
    for key in ("pass", "pwd", "official_pass", "verified_pwd"):
        assert_kelly_skip({key: SECRET})
        assert_spec_declines({key: SECRET})
        assert_describe_na({key: SECRET})
    # Served skip logs never carry the credential, any dress.
    skip = decision(free_margin=0)
    assert skip["decision"] == "skip"
    for log in (f"pass={SECRET}", f"pass {SECRET}",
                f"official pass={SECRET}",
                f"{nato('pass')} {SECRET}",
                f"{braille('pass')} {SECRET}",
                f"pass_rate {SECRET}", f"pwd_index {SECRET}",
                f"pass count {SECRET}",
                chunked(f"pass={SECRET}", ".")):
        rendered = describe_min_lot(
            {**skip, "log": log}, equity=100)
        assert SECRET not in rendered, log


def test_honest_pass_pwd_telemetry_preserved():
    honest = {"pass_rate": 0.92, "pwd_index": 3,
              "pass_count": 12}
    assert kelly(wins(honest))["source"] == "journal"
    out = size_for_risk(20, 10, spec(honest))
    assert out.verdict == "ok" and out.ok
    assert "n/a" not in describe_min_lot(
        {**decision(), **honest}, equity=100)
    for note in ("pass_rate 0.92", "pwd_index 3",
                 "pass_count 12", "pass rate 95"):
        assert kelly(wins({"note": note}))["source"] == "journal"
        assert size_for_risk(
            20, 10, spec({"note": note})).verdict == "ok"
    skip = decision(free_margin=0)
    for log in ("pass_rate 0.92", "pwd_index 3",
                "pass_count 12"):
        assert log in describe_min_lot(
            {**skip, "log": log}, equity=100)
    # Telemetry label + secret-shaped value is a credential.
    for key in ("pass_rate", "pwd_index", "pass_count"):
        assert_kelly_skip({key: SECRET})
        assert_spec_declines({key: SECRET})
        assert_describe_na({key: SECRET})


# ------------------------------------------------ boundary hairs

def test_kelly_cap_floor_exact_hairs():
    # Exactly-on cap: fraction never past the exact ceiling.
    for cap in (Decimal("0.02"), Fraction(1, 50)):
        out = kelly(wins(), cap=cap)
        assert out["source"] == "journal"
        assert Fraction(out["fraction"]) <= Fraction(cap)
        assert out["fraction"] > 0.0199
    # Hair under the cap binds tighter; hair over never
    # mints past the granted ceiling either.
    under = Decimal("0.02") - Decimal(1) / Decimal(10) ** 18
    out = kelly(wins(), cap=under)
    assert Fraction(out["fraction"]) <= Fraction(under)
    over = Fraction(1, 50) + Fraction(1, 10 ** 18)
    out = kelly(wins(), cap=over)
    assert Fraction(out["fraction"]) <= over
    assert out["fraction"] > 0.0199
    # Cold start a hair over the cap clamps to the cap.
    out = kelly([], cap=Fraction(1, 50),
                cold_start=Fraction(1, 50)
                + Fraction(1, 10 ** 18))
    assert Fraction(out["fraction"]) <= Fraction(1, 50)
    # Floor exactly-on / hair over: losing rows floor at
    # (never under) the exact floor.
    for floor in (Decimal("0.005"), Fraction(1, 200),
                  Fraction(1, 200) + Fraction(1, 10 ** 18)):
        out = kelly(wins(r=-1.0), floor=floor)
        assert out["source"] == "journal"
        assert Fraction(out["fraction"]) >= Fraction(floor)
        assert out["fraction"] < 0.0051


def test_size_min_lot_exact_hairs():
    # Raw exactly at the minimum: no override flag.
    out = size_for_risk(Decimal(20), 20, spec())
    assert out.verdict == "ok" and out.lots == Decimal("0.01")
    assert out.min_override is False and out.ok
    # Hair under: floors UP to the minimum, flagged, trades.
    out = size_for_risk(
        Decimal(20) - Decimal(1) / Decimal(10) ** 18,
        20, spec())
    assert out.verdict == "ok" and out.lots == Decimal("0.01")
    assert out.min_override is True and out.ok
    # Hair over: minimum lots, no override.
    out = size_for_risk(
        Fraction(20) + Fraction(1, 10 ** 18), 20, spec())
    assert out.verdict == "ok" and out.lots == Decimal("0.01")
    assert out.min_override is False and out.ok
    # Volume cap exactly-on passes at the cap; a hair under
    # the step multiple floors to the step below.
    out = size_for_risk(20, 10, spec({"volume_max": Decimal("0.02")}))
    assert out.verdict == "ok" and out.lots == Decimal("0.02")
    out = size_for_risk(
        20, 10,
        spec({"volume_max": Fraction(1, 50)
              - Fraction(1, 10 ** 18)}))
    assert out.verdict == "ok" and out.lots == Decimal("0.01")


def test_min_lot_boundary_exact_hairs():
    # Free margin exactly covering min risk accepts; a hair
    # under skips; a hair over accepts.
    assert decision(free_margin=Decimal(20),
                    equity=1000)["decision"] == "accept"
    assert decision(
        free_margin=Fraction(20) - Fraction(1, 10 ** 18),
        equity=1000)["decision"] == "skip"
    assert decision(
        free_margin=Fraction(20) + Fraction(1, 10 ** 18),
        equity=1000)["decision"] == "accept"
    # Target exactly at min risk: normal sizing (lots None);
    # hair under: min-lot floor lots.
    out = decision(target_risk=Decimal(20))
    assert out["decision"] == "accept" and out["lots"] is None
    out = decision(
        target_risk=Fraction(20) - Fraction(1, 10 ** 18))
    assert out["decision"] == "accept"
    assert out["lots"] == 0.01
    # Exactly 15% does not exceed; a hair over flags AND
    # still renders; a hair under neither flags nor hides.
    out = decision(sl_distance=15)
    assert out["exceeds_halt_allowance"] is False
    assert "n/a" not in describe_min_lot(out, equity=100)
    for sl in (Fraction(15) + Fraction(1, 10 ** 18),
               Decimal(15) + Decimal(1) / Decimal(10) ** 18):
        out = decision(sl_distance=sl)
        assert out["decision"] == "accept"
        assert out["lots"] == 0.01
        assert out["exceeds_halt_allowance"] is True
        rendered = describe_min_lot(out, equity=100)
        assert "exceeds the 15%" in rendered, rendered
    out = decision(sl_distance=Fraction(15)
                   - Fraction(1, 10 ** 18))
    assert out["exceeds_halt_allowance"] is False
    assert "n/a" not in describe_min_lot(out, equity=100)
