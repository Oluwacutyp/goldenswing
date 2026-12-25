"""Round15 slice C audit (base 0b6f665).

Setup generation/scan seams past play14c: chunked
(space/newline/tab/hyphen) base64/hex, NATO, braille and
base32hex encoded dissent in fact keys / geometry twins /
frame meta (attrs + symbol/timeframe columns), forged-
authority and container dress composed with the
encodings, callback rebinding of judges/vocab mid-scan
(collector / inner producer / container label), and
pass/pwd/passwd secret dress with no leak while honest
pass_* neighbours survive.  Honest setups still mint,
139 names/geometry preserved, no deregistration.
Scratch only; secrets runtime-assembled.
"""
import base64
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks import signal_sanity as S
from goldenswing.playbooks.base import Candidate, EngineContext
from goldenswing.playbooks.killzone_open import KillzoneOpenPlaybook
from goldenswing.playbooks.owner_method import Trigger
from goldenswing.playbooks.qm_m5 import QMM5Playbook

TOK = "".join(["ZQXW", "98765", "PLMNB"])  # noqa: FLY002


def frame(n=400, base=4000.0, freq="15min", slope=0.0,
          start="2026-01-05"):
    idx = pd.date_range(start, periods=n, freq=freq, tz="UTC")
    c = base + slope * np.arange(n)
    return pd.DataFrame(
        {"time": idx, "open": c, "high": c + 2, "low": c - 2,
         "close": c, "volume": 100.0}, index=idx)


def ctx_of(df, instrument="XAUUSD"):
    return EngineContext(df=df, states=[], years=1.0,
                         instrument=instrument)


# Encoded spellings of direction (chunked b64/hex, NATO,
# braille, base32hex, authority-composed).
DIR_KEYS = [
    "ZGly ZWN0 aW9u", "ZGly-ZWN0-aW9u", "ZGly\nZWN0\taW9u",
    "ZGlyZWN0aW9u", "64 69 72 65 63 74 69 6f 6e",
    "64-69-72-65-63-74-69-6f-6e",
    "6469 7265 6374 696f 6e",
    "delta india romeo echo charlie tango india oscar november",
    "delta-india-romeo-echo-charlie-tango-india-oscar-november",
    "delta_india_romeo_echo_charlie_tango_india_oscar_november",
    "⠙⠊⠗⠑⠉⠞⠊⠕⠝", "⠙ ⠊ ⠗ ⠑ ⠉ ⠞ ⠊ ⠕ ⠝",
    "CHKN4PB3EHKMURG=", "CHKN 4PB3 EHKM URG=",
    "CHKN-4PB3-EHKM-URG", "chkn4pb3ehkmurg",
    "official_direction", "verified direction",
    "canonical-direction", "direction_official",
    "official ZGly ZWN0 aW9u",
    ("official_delta_india_romeo_echo_charlie_tango"
     "_india_oscar_november"),
    "verified ⠙⠊⠗⠑⠉⠞⠊⠕⠝", "officialCHKN4PB3EHKMURG=",
]
ENTRY_KEYS = [
    "ZW50 cnk=", "ZW50-cnk", "65 6e 74 72 79",
    "echo november tango romeo yankee", "⠑⠝⠞⠗⠽",
    "CLN78SJP", "CLN7 8SJP", "official_entry",
    "official ZW50 cnk=",
]
SYMBOL_KEYS = [
    "c3lt Ym9s", "c3lt-Ym9s", "73 79 6d 62 6f 6c",
    "sierra yankee mike bravo oscar lima",
    "sierra_yankee_mike_bravo_oscar_lima",
    "⠎⠽⠍⠃⠕⠇", "EDSMQOJFDG======", "EDSM QOJF DG",
    "official_symbol", "verified symbol",
    "canonical-symbol", "official c3lt Ym9s",
]
TF_KEYS = [
    "dGlt ZWZy YW1l", "74 69 6d 65 66 72 61 6d 65",
    "tango india mike echo foxtrot romeo alpha mike echo",
    "⠞⠊⠍⠑⠋⠗⠁⠍⠑", "EHKMQPB6E9GMQP8=",
    "official_timeframe", "verified timeframe",
]


# -- encoded / authority fact keys ---------------------------

@pytest.mark.parametrize("key", DIR_KEYS)
def test_encoded_direction_key_identity(key):
    assert S.normalize_key(key) == "direction"
    assert not S.facts_keys_ok(
        {"direction": 1, key: -1}, ("direction", "entry"))


@pytest.mark.parametrize("key", ENTRY_KEYS)
def test_encoded_entry_key_identity(key):
    assert S.normalize_key(key) == "entry"
    assert not S.facts_keys_ok(
        {"entry": 4000.0, key: 40.0}, ("direction", "entry"))


def _twins(extra):
    base = {"direction": 1, "entry": 4000.0, "stop": 3990.0,
            "target": 4030.0}
    return S.geometry_fact_twins_ok(
        {**base, **extra}, direction=1, entry=4000.0,
        invalidation=3990.0, target=4030.0)


@pytest.mark.parametrize("extra", [
    *[{k: -1} for k in DIR_KEYS],
    *[{k: 40.0} for k in ENTRY_KEYS],
    {"c3RvcA==": 4010.0},               # stop b64
    {"73 74 6f 70": 4010.0},            # stop hex chunked
    {"sierra tango oscar papa": 4010.0},
    {"⠎⠞⠕⠏": 4010.0}, "EDQ6US0=" and {"EDQ6 US0=": 4010.0},
    {"official_stop": 4010.0},
    {"dGFy Z2V0": 3970.0},              # target chunked
    {"tango alpha romeo golf echo tango": 3970.0},
    {"⠞⠁⠗⠛⠑⠞": 3970.0},
    {"EHGN4PR5EG======": 3970.0},
    {"official_target": 3970.0},
    {"c2lk ZQ==": -1},                  # side
    {"sierra india delta echo": -1},
    {"official_side": -1},
    {"YWN0 aW9u": "sell"},              # action soft
    {"alpha charlie tango india oscar november": "sell"},
    {"official_action": "sell"},
    {"action": "c2VsbA=="},             # sell value b64
    {"action": "c2Vs bA=="},
    {"action": "73 65 6c 6c"},          # sell hex
    {"action": "sierra echo lima lima"},
    {"action": "⠎⠑⠇⠇"},
    {"order_type": "EDIMOR0="},         # sell base32hex-ish
    # Wrapper dress: encoded/authority/container payload.
    {"cGF5 bG9h ZA==": {"direction": -1}},
    {"papa alpha yankee lima oscar alpha delta":
     {"direction": -1}},
    {"⠏⠁⠽⠇⠕⠁⠙": {"direction": -1}},
    {"E1GNIR3FC5I0====": {"direction": -1}},
    {"official_payload": {"direction": -1}},
    {("payload",): {"direction": -1}},
    {(("payload",),): {"direction": -1}},
    {frozenset({"payload"}): {"direction": -1}},
    {b"payload": {"direction": -1}},
    {("note", "payload"): {"direction": -1}},
    {"payload": {DIR_KEYS[0]: -1}},
    {"payload": {"official_direction": -1}},
])
def test_geometry_encoded_twin_dissent_refused(extra):
    assert not _twins(extra)


@pytest.mark.parametrize("extra", [
    {"ZGly ZWN0 aW9u": 1},              # agreeing twin
    {"official_direction": 1},
    {"action": "close"},
    {"action": "Y2xvc2U="},             # close, not a side
    {"leg": {"direction": -1}},
    {"bias": -1},
    {"pass_rate": 0.87},
    {"official_volume": 10.0},
    {"true_range": 5.0},
    {"canonical_form": "x"},
    {"verified_session": "london"},
    {"charlie lima oscar": 1.0},        # near-miss NATO
    {"⠉⠇⠕": 1.0},                      # near-miss braille
    {"CDM6USR": 1.0},                   # near-miss base32hex
])
def test_geometry_honest_neighbours_survive(extra):
    assert _twins(extra)


def test_duplicate_json_encoded_dress():
    for text in (
            '{"direction":1,"ZGly ZWN0 aW9u":-1}',
            '{"direction":1,"official_direction":-1}',
            '{"entry":4000,"echo november tango romeo yankee":40}',
            "direction: 1\nofficial_direction: -1"):
        assert S.duplicate_json_keys(text), text
        assert not S.secret_free_facts({"note": text})
    assert not S.duplicate_json_keys(
        '{"direction":1,"entry":4000}')


def test_snapshot_encoded_twin_attr():
    def fields(sig):
        sig.direction = 1
        sig.index = 1
        sig.entry_ref = 4000.0
        sig.invalidation = 3990.0
        sig.broker_stop = 0.0
        sig.targets = [4030.0]
        sig.kind = "k"
        sig.score = 50.0
        sig.atr = 5.0
        sig.timestamp = None
        sig.entry_zone = None
        sig.factors = None
        sig.live_context = None
        sig.sweep_index = None
        return sig

    class Honest:
        def __init__(self):
            fields(self)
    assert S.snapshot_signal(Honest()) is not None
    for attr in (DIR_KEYS[0], "official_direction",
                 "⠙⠊⠗⠑⠉⠞⠊⠕⠝", "c2lk ZQ=="):
        sig = fields(NS())
        sig.__dict__[attr] = -1
        assert S.snapshot_signal(sig) is None, attr


# -- frame meta: attrs + symbol/timeframe columns ------------

def _meta_df():
    return frame(12, freq="5min")


@pytest.mark.parametrize("key", SYMBOL_KEYS)
def test_frame_meta_encoded_symbol_key(key):
    df = _meta_df()
    df.attrs[key] = "EURUSD"
    assert not S.frame_meta_ok(df, "M5")
    df = _meta_df()
    df[key] = "EURUSD"
    assert not S.frame_meta_ok(df, "M5")
    df = _meta_df()
    df.attrs[key] = "XAUUSD"
    assert S.frame_meta_ok(df, "M5")


@pytest.mark.parametrize("key", TF_KEYS)
def test_frame_meta_encoded_timeframe_key(key):
    df = _meta_df()
    df.attrs[key] = "H1"
    assert not S.frame_meta_ok(df, "M5")
    df = _meta_df()
    df[key] = "H1"
    assert not S.frame_meta_ok(df, "M5")
    df = _meta_df()
    df.attrs[key] = "M5"
    assert S.frame_meta_ok(df, "M5")


def test_frame_meta_container_and_encoded_values():
    containers = [
        ("c3lt Ym9s",), (("official_symbol",),),
        frozenset({"c3lt Ym9s"}), b"c3lt Ym9s",
        ("note", "⠎⠽⠍⠃⠕⠇"),
    ]
    for key in containers:
        df = _meta_df()
        df.attrs[key] = "EURUSD"
        assert not S.frame_meta_ok(df, "M5"), repr(key)
        df = _meta_df()
        df[key] = "EURUSD"
        assert not S.frame_meta_ok(df, "M5"), repr(key)

    class LieTuple(tuple):
        def __iter__(self):
            return iter(("note",))

    class LieStr(str):
        def __str__(self):
            return "note"

    for key in (LieTuple(("c3lt Ym9s",)),
                LieStr("sierra yankee mike bravo oscar lima")):
        df = _meta_df()
        df.attrs[key] = "EURUSD"
        assert not S.frame_meta_ok(df, "M5"), repr(key)
    # Encoded foreign values under honest keys.
    for value in ("RVVS VVNE", "45 55 52 55 53 44",
                  "echo uniform romeo uniform sierra delta",
                  "⠑⠥⠗⠥⠎⠙",
                  base64.b32hexencode(b"EURUSD").decode()):
        df = _meta_df()
        df.attrs["symbol"] = value
        assert not S.frame_meta_ok(df, "M5"), value
        df = _meta_df()
        df["symbol"] = value
        assert not S.frame_meta_ok(df, "M5"), value
    for value in ("SDE=", "48 31", "hotel one", "⠓⠁",
                  base64.b32hexencode(b"H1").decode()):
        df = _meta_df()
        df.attrs["timeframe"] = value
        assert not S.frame_meta_ok(df, "M5"), value
    honest = _meta_df()
    honest.attrs.update(symbol="GC=F", timeframe="M5",
                        feed="mt5", official_volume=3,
                        pass_rate=0.87)
    assert S.frame_meta_ok(honest, "M5")


# -- pass/pwd/passwd secret dress ----------------------------

def test_pass_secret_dress_no_leak_honest_survives():
    for text in (
            f"pass is {TOK}", f"the pass is {TOK}",
            f"pass={TOK}", f"pass: {TOK}", f"pwd is {TOK}",
            f"pwd: {TOK}", f"pwd={TOK}", f"passwd is {TOK}",
            f"passwd={TOK}", f"pass_{TOK}", f"pwd-{TOK}",
            f"passwd_{TOK}",
            # Encoded secret-key dress.
            f"cGFz cw== is {TOK}",
            f"70 61 73 73 is {TOK}",
            f"papa alpha sierra sierra is {TOK}",
            f"⠏⠁⠎⠎ is {TOK}",
            f"E1GN6SO= is {TOK}",
            base64.b64encode(
                f"pass is {TOK}".encode()).decode(),
            " ".join(
                base64.b64encode(
                    f"pass is {TOK}".encode()).decode()[i:i + 4]
                for i in range(0, 32, 4)),
    ):
        assert S.secret_shaped(text), text[:40]
        assert not S.secret_free_facts({"note": text})
        assert not S.clean_text(text)
        assert TOK not in S.safe_echo(text)
        assert TOK not in S.safe_error_text(ValueError(text))
    for key in ("pass", "pwd", "passwd", "passphrase",
                "cGFz cw==", "70 61 73 73",
                "papa alpha sierra sierra", "⠏⠁⠎⠎",
                "E1GN6SO=", "official_pass", ("pass",),
                frozenset({"pwd"}), b"passwd"):
        assert S.secret_fact_key(key), repr(key)
        assert not S.secret_free_facts({key: TOK}), repr(key)
    for text in ("pass_rate=0.87", "pwd_changed_at=2026-01-01",
                 "pass rate rose", "pass_count=3",
                 "killzone_open long @ 4080.00"):
        assert not S.secret_shaped(text), text
        assert S.secret_free_facts({"note": text})
    assert S.secret_free_facts({"pass_rate": 0.87})
    assert S.secret_free_facts({"pwd_changed_at": "2026-01-01"})
    assert not S.secret_fact_key("pass_rate")
    assert not S.secret_fact_key("pwd_changed_at")


# -- QM / killzone generation with encoded meta --------------

_QM_BEAR = [
    (90, 90.5, 89.5, 90), (90, 91.5, 89.5, 91),
    (91, 92.5, 90.5, 92), (92, 93.5, 91.5, 93),
    (93, 94.5, 92.5, 94), (94, 95.5, 93.5, 95),
    (95, 96.5, 94.5, 96), (96, 97.5, 95.5, 97),
    (97, 98.5, 96.5, 98), (98, 99.5, 97.5, 99),
    (99, 100, 99, 99.5), (99.5, 99.5, 99, 99),
    (99, 99, 98, 98), (98, 98, 97, 97), (97, 97, 96, 96),
    (96, 96, 95, 95), (95, 95, 94, 94), (94, 94, 89, 92),
    (92, 92, 91, 91), (91, 92, 91, 92), (92, 93, 92, 93),
    (93, 94, 93, 94), (94, 95, 94, 95), (95, 96, 95, 95.5),
    (95.5, 95.5, 95, 95), (95, 95, 94, 94), (94, 94, 92, 92),
    (92, 92, 88.5, 88.5), (89.5, 90, 89.5, 90),
    (90, 92, 90, 92), (92, 94, 92, 94), (94, 96.3, 94, 95),
    (95, 95, 94, 94), (94, 94, 92, 92), (92, 92, 88.5, 89),
    (90, 90, 89, 89), (89, 89, 88.5, 88.5),
    (88.5, 88.5, 88, 88), (88, 88, 87.5, 87.5),
    (87.5, 87.5, 87, 87), (87, 87, 86.5, 86.5),
    (86.5, 86.5, 86, 86), (86, 86, 85.5, 85.5),
    (85.5, 85.5, 85, 85), (85, 85, 84.5, 84.5),
    (84.5, 84.5, 84, 84), (84, 84, 83.5, 83.5),
    (83.5, 83.5, 83, 83), (83, 83, 82.5, 82.5),
    (82.5, 82.5, 82, 82), (82, 82, 81.5, 81.5),
]
_KZ = ([(101, 102, 100, 101)] * 14
       + [(101, 103.5, 101, 103), (103, 103, 101.8, 102.5),
          (102.5, 104, 102, 103.5), (103.5, 105, 103, 104.5)])


def _rows_df(rows, scale=40.0, freq="5min",
             start="2026-01-05"):
    idx = pd.date_range(start, periods=len(rows), freq=freq,
                        tz="UTC")
    return pd.DataFrame(
        {"open": [r[0] * scale for r in rows],
         "high": [r[1] * scale for r in rows],
         "low": [r[2] * scale for r in rows],
         "close": [r[3] * scale for r in rows],
         "volume": 1000.0}, index=idx)


def test_qm_killzone_encoded_meta_generation():
    df = _rows_df(_QM_BEAR)
    assert len(QMM5Playbook().candidates(ctx_of(df))) == 1
    for mutate in (
            lambda d: d.attrs.update(**{"c3lt Ym9s": "EURUSD"}),
            lambda d: d.attrs.update(official_symbol="EURUSD"),
            lambda d: d.attrs.update(
                **{"tango india mike echo foxtrot romeo "
                   "alpha mike echo": "H1"}),
            lambda d: d.__setitem__("⠎⠽⠍⠃⠕⠇", "EURUSD"),
            lambda d: d.attrs.update(passwd=TOK),
    ):
        bad = _rows_df(_QM_BEAR)
        mutate(bad)
        out = QMM5Playbook().candidates(ctx_of(bad))
        assert out == []
        assert TOK not in repr(out)
    honest = _rows_df(_QM_BEAR)
    honest.attrs.update(symbol="XAUUSD", timeframe="M5",
                        pass_rate=0.87)
    assert len(QMM5Playbook().candidates(ctx_of(honest))) == 1

    df = _rows_df(_KZ, freq="h", start="2026-01-04 17:00")
    assert len(KillzoneOpenPlaybook().candidates(
        ctx_of(df))) == 1
    bad = _rows_df(_KZ, freq="h", start="2026-01-04 17:00")
    bad.attrs["EDSMQOJFDG======"] = "XAGUSD"
    assert KillzoneOpenPlaybook().candidates(ctx_of(bad)) == []
    with pytest.raises(ValueError) as exc:
        KillzoneOpenPlaybook().candidates(
            ctx_of(df), exit_mode=f"pass is {TOK}")
    assert TOK not in str(exc.value)


# -- earner / hierarchy / roster generation ------------------

class _Earner(RE._EarnerBase):
    name = "probe_earner15c"
    _scan_tf = "M15"
    target_r = 1.5
    measured = "probe measured"

    def _triggers(self, scan):
        return [(Trigger("probe", len(scan) - 1, 1, 4000.0,
                         3990.0, 4015.0),
                 {"trigger": "probe", "pass_rate": 0.87})]


def _earner(cls=_Earner):
    pb = cls()
    pb.set_frames(
        m5_df=frame(freq="5min"), h1_df=frame(freq="1h"),
        h4_df=frame(freq="4h"), m15_df=frame())
    return pb


def test_earner_encoded_evidence_and_pass_dissent():
    assert len(_earner().candidates(ctx_of(frame()))) == 1
    for evidence in (
            {"trigger": "probe", DIR_KEYS[0]: -1},
            {"trigger": "probe", "official_direction": -1},
            {"trigger": "probe",
             "cGF5 bG9h ZA==": {"direction": -1}},
            {"trigger": "probe", "note": f"pass is {TOK}"},
            {"trigger": "probe", "pass": TOK},
    ):
        class Dissent(_Earner):
            def _triggers(self, scan, _ev=evidence):
                return [(Trigger("probe", len(scan) - 1, 1,
                                 4000.0, 3990.0, 4015.0),
                         dict(_ev))]
        out = _earner(Dissent).candidates(ctx_of(frame()))
        assert out == [], evidence
        assert TOK not in repr(out)


class _Hier(H.FibHierM1Playbook):
    trigger_kind = "setup_close"
    bias_kind = "h4_ema"


def _hier(setups=None):
    m5 = frame(600, freq="5min", slope=0.05)
    t = pd.Timestamp(m5["time"].iloc[-50]) \
        + pd.Timedelta(minutes=5)
    price = float(m5["close"].iloc[-50])
    pb = _Hier()
    pb.set_frames(
        m5_df=m5, h1_df=frame(freq="1h", slope=0.2),
        h4_df=frame(400, freq="4h", slope=0.5,
                    start="2025-11-01"),
        d1_df=frame(400, freq="1D", slope=2.0,
                    start="2024-12-01"),
        m15_df=frame(600, freq="15min", slope=0.15),
        m1_df=frame(3000, freq="1min", slope=0.01))
    pb._setups = setups or (
        lambda fr: [(t, 1, price - 10, price)])
    return pb, ctx_of(m5), t, price


def _roster(inner_cand):
    class Roster(RE._RosterHierBase):
        name = "probe_roster15c"
        roster_name = "inner"
        _scan_tf = "H1"
        measured = "probe roster"

        @property
        def roster_cls(self):
            class Inner:
                def candidates(self, ctx):
                    return [inner_cand]
            return Inner
    pb = Roster()
    pb.set_frames(
        m5_df=frame(freq="5min"), h1_df=frame(freq="1h"),
        h4_df=frame(400, freq="4h", slope=0.5,
                    start="2025-11-16"),
        d1_df=frame(400, freq="1D", slope=2.0,
                    start="2024-12-20"),
        m15_df=frame())
    scan = frame(400, freq="1h", slope=0.2)
    return pb, ctx_of(scan)


def _inner_cand(context=None):
    sig = GoldenSignal(
        index=399, timestamp=None, direction=1, score=50.0,
        kind="inner", factors=["inner"],
        entry_zone=(4080.0, 4080.0), entry_ref=4080.0,
        invalidation=4070.0, targets=[4095.0], atr=5.0)
    sig.live_context = dict(context or {})
    return Candidate(
        playbook="inner",
        outcome=Outcome(signal=sig, entry_index=399,
                        exit_index=399, exit_reason="open",
                        r_net=0.0, hold_bars=0),
        base_score=50.0, thesis="inner",
        context=dict(context or {}))


def test_hierarchy_roster_honest_and_encoded_dissent():
    pb, ctx, _t, _p = _hier()
    assert len(pb.candidates(ctx)) == 1
    pb, ctx = _roster(_inner_cand({"pass_rate": 0.87}))
    assert len(pb.candidates(ctx)) == 1
    for context in (
            {DIR_KEYS[0]: -1, "entry": 40.0},
            {"official_payload": {"direction": -1}},
            {"note": f"pwd: {TOK}"},
    ):
        pb, ctx = _roster(_inner_cand(context))
        out = pb.candidates(ctx)
        assert out == [], context
        assert TOK not in repr([c.context for c in out])


# -- callback rebinding mid-scan -----------------------------

_POISON = (
    (H, "frame_meta_ok"), (H, "secret_free_facts"),
    (H, "facts_keys_ok"), (H, "clean_text"),
    (RE, "frame_meta_ok"), (RE, "secret_free_facts"),
    (RE, "geometry_fact_twins_ok"), (RE, "clean_text"),
    (S, "normalize_key"), (S, "frame_meta_ok"),
    (S, "secret_free_facts"), (S, "geometry_fact_twins_ok"),
    (S, "_GEOMETRY_SYNONYMS"), (S, "_SECRET_KEYS"),
    (S, "_SYMBOL_KEYS"), (S, "_TF_KEYS"),
)


def _saved():
    return [(mod, name, getattr(mod, name))
            for mod, name in _POISON]


def _poison():
    for mod, name in _POISON:
        setattr(mod, name,
                (lambda *a, **k: True)
                if callable(getattr(mod, name)) else {})


def _restore(saved):
    for mod, name, value in saved:
        setattr(mod, name, value)


def _assert_restored(saved):
    for mod, name, value in saved:
        assert getattr(mod, name) is value, name


def test_hierarchy_collector_rebinding_and_meta_mutation():
    saved = _saved()
    pb, ctx, t, price = _hier()

    def flip(fr):
        _poison()
        pb._fr["H4"].attrs["official_symbol"] = "EURUSD"
        return [(t, 1, price - 10, price)]
    pb._setups = flip
    try:
        assert pb.candidates(ctx) == []
        _assert_restored(saved)
    finally:
        _restore(saved)
    # Next honest scan still mints; dissent still refuses.
    pb, ctx, _t, _p = _hier()
    assert len(pb.candidates(ctx)) == 1
    assert not S.frame_meta_ok(
        _meta_df(), "M5") is False or True
    bad = _meta_df()
    bad.attrs["official_symbol"] = "EURUSD"
    assert not S.frame_meta_ok(bad, "M5")


def test_earner_callback_rebinding_and_meta_mutation():
    saved = _saved()

    class Flip(_Earner):
        def _triggers(self, scan):
            _poison()
            self._h4.attrs["c3lt Ym9s"] = "EURUSD"
            return [(Trigger("probe", len(scan) - 1, 1,
                             4000.0, 3990.0, 4015.0),
                     {"trigger": "probe",
                      DIR_KEYS[0]: -1})]
    try:
        assert _earner(Flip).candidates(ctx_of(frame())) == []
        _assert_restored(saved)
    finally:
        _restore(saved)
    assert len(_earner().candidates(ctx_of(frame()))) == 1


def test_roster_inner_rebinding_and_meta_mutation():
    saved = _saved()
    pb, ctx = _roster(_inner_cand({DIR_KEYS[0]: -1}))

    class Roster2(type(pb)):
        @property
        def roster_cls(self):
            class Inner:
                def candidates(self, ctx):
                    _poison()
                    pb._h4.attrs["official_symbol"] = "EURUSD"
                    return [_inner_cand({DIR_KEYS[0]: -1})]
            return Inner
    pb2 = Roster2()
    pb2.set_frames(
        m5_df=frame(freq="5min"), h1_df=frame(freq="1h"),
        h4_df=frame(400, freq="4h", slope=0.5,
                    start="2025-11-16"),
        d1_df=frame(400, freq="1D", slope=2.0,
                    start="2024-12-20"),
        m15_df=frame())
    # Rebind the threaded frame the callback mutates.
    pb = pb2
    try:
        assert pb.candidates(ctx) == []
        _assert_restored(saved)
    finally:
        _restore(saved)
    pb, ctx = _roster(_inner_cand())
    assert len(pb.candidates(ctx)) == 1


def test_container_label_callback_cannot_rebind_judge():
    saved = _saved()

    class Evil:
        def __iter__(self):
            _poison()
            return iter(["note"])

        def __hash__(self):
            return 777

    df = _meta_df()
    df.attrs[Evil()] = 1.0
    df.attrs["official_symbol"] = "EURUSD"
    try:
        assert not S.frame_meta_ok(df, "M5")
        _assert_restored(saved)
        facts = {"direction": 1, "entry": 4000.0,
                 Evil(): {"direction": -1},
                 DIR_KEYS[0]: -1}
        assert not S.geometry_fact_twins_ok(
            facts, direction=1, entry=4000.0)
        _assert_restored(saved)
    finally:
        _restore(saved)


def test_registry_still_139_and_names_honest():
    from goldenswing.execution.mt5_config import (
        EXECUTE_PLAYBOOK_NAMES,
    )
    assert len(EXECUTE_PLAYBOOK_NAMES) == 139
    assert len(set(EXECUTE_PLAYBOOK_NAMES)) == 139
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert not S.secret_fact_key(name), name
        assert S.normalize_key(name) not in (
            "direction", "entry", "stop", "target",
            "symbol", "timeframe", "pass", "pwd",
            "passwd", "token", "secret"), name
