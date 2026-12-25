"""Census round13 slice C: persistence/counts/evidence.

New angles past census12c/geo13: confusable scripts beyond the
prior Cyrillic/Greek tables (Armenian/Cherokee/Canadian/IPA/
Coptic/accented), invisible VS twins, encoded dissent/secret
(rot13/atbash/base64/base32/hex/quoted-printable/reversed/
spaced/dotted/url/entity), duplicate-key JSON respellings,
descriptor/container/generator flips, callback TOCTOU,
Fraction/Decimal hairs, secret dress into persisted/exported
census state, evil tz/int, phrase/number-word count dissent.
Honest fields and all registry names stay pinned surviving.
"""
from __future__ import annotations

import base64
import codecs
import collections
import json
from decimal import Decimal
from fractions import Fraction
from typing import ClassVar

import pandas as pd
import pytest
import test_stale_numbers as stale

from goldenswing import state_io as sio
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.live import census_evidence as ce

# Confusable respellings of "password" / "do not trade".
CONFUSABLE_SECRET = [
    "p\u0561ssword: hunter2",          # Armenian a
    "passw\u0578rd: hunter2",          # Armenian o
    "\u13e2\u13aa\u13da\u13da\u13d4\u0578rd: hunter2",  # Cherokee
    "\u1438assword: hunter2",          # Canadian
    "p\u0251ssw\u0254rd: hunter2",     # IPA
    "p\u2c81ssw\u2c9frd: hunter2",     # Coptic
    "p\u00e0ssw\u00f6rd: hunter2",     # accented
    "p\u0430ssword: hunter2",          # Cyrillic (prior table)
    "password\ufe0f: hunter2",         # VS twin
    "pass\ufe0fword: hunter2",
    "passw\u200dord: hunter2",         # ZWJ twin
]
CONFUSABLE_DISSENT = [
    "d\u00f2 not trade", "do n\u0151t trade",
    "d\u0578 not trade", "do n\u0578t trade",
    "do not tr\u0561de", "do\ufe0f not trade",
]


def _encoded(text):
    return [
        codecs.encode(text, "rot13"),
        text.translate(str.maketrans(
            "abcdefghijklmnopqrstuvwxyz"
            "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
            "zyxwvutsrqponmlkjihgfedcba"
            "ZYXWVUTSRQPONMLKJIHGFEDCBA")),
        base64.b64encode(text.encode()).decode(),
        base64.b32encode(text.encode()).decode(),
        text.encode().hex(),
        "".join(f"={b:02X}" for b in text.encode()),
        text[::-1],
        " ".join(text.replace(" ", "")),
        ".".join(text.replace(" ", "")),
        "".join(f"%{b:02x}" for b in text.encode()),
        "".join(f"&#{ord(c)};" for c in text),
    ]


@pytest.mark.parametrize("text", CONFUSABLE_SECRET
                         + CONFUSABLE_DISSENT
                         + _encoded("password: hunter2")
                         + _encoded("do not trade"))
def test_census_reason_confusable_encoded_never_rides(text):
    assert ce._str_or_none(text) is None
    assert ce.census_unavailable(text)["reason"] == \
        "census evidence not recorded"


@pytest.mark.parametrize("text", [
    "139 playbooks are shadow", "139 playbooks, all shadow",
    "all playbooks shadow", "every playbook is recorded only",
    "one hundred thirty-nine playbooks are shadow",
    "one hundred thirty-nine playbooks vote",
    "139 playbooks vote", "zero families carry weight",
    "no family carries decision weight",
    "families never vote", "voting is disabled",
    "thirty-one playbooks", ("a hundred and thirty-nine "
    "playbooks, none live"),
])
def test_census_reason_phrase_count_dissent_never_rides(text):
    assert ce.census_unavailable(text)["reason"] == \
        "census evidence not recorded"


@pytest.mark.parametrize("text", [
    "token_count=5", "fencing_token=7", "session_london",
    "session_id=<redacted>", "pin_bar=3", "sweep_index=2",
    "planned_targets=3", "margin_used=10", "currency_usd",
    "stop_loss=2650", "passphrase=<redacted>",
    "password=<redacted>", "token_count 5",
    "no shadow tier", "139 playbooks, all live",
    "one hundred thirty-nine playbooks, all live",
])
def test_census_honest_fields_survive(text):
    assert ce._str_or_none(text) == text


def test_census_all_registry_names_survive():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert ce._str_or_none(name) == name
        assert not sio.secret_bearing({name: 1})
        assert not sio.secret_bearing({"note": name})


@pytest.mark.parametrize("text", CONFUSABLE_SECRET
                         + _encoded("password: hunter2"))
def test_state_secret_text_confusable_encoded_refused(
        text, tmp_path):
    assert sio.secret_bearing({"note": text})
    with pytest.raises(ValueError):
        sio.atomic_write_json(tmp_path / "s.json",
                              {"note": text})


@pytest.mark.parametrize("key", [
    "p\u0561ssword", "passw\u0578rd", "p\u0251ssw\u0254rd",
    "p\u2c81ssword", "\u13e2assword", "\u1438assword",
    codecs.encode("password", "rot13"), "kzhhdliw",
    "drowssap", base64.b32encode(b"password").decode(),
    base64.b64encode(b"password").decode(),
    b"password".hex(), "pass\ufe0fword",
])
def test_state_secret_key_aliases_refused(key):
    assert sio.secret_bearing({key: "hunter2"})


@pytest.mark.parametrize("shape", [
    {"token_count": 5}, {"fencing_token": 7},
    {"session_london": 1}, {"pin_bar": 3},
    {"sweep_index": 2}, {"planned_targets": 3},
    {"margin_used": 10}, {"currency_usd": 1},
    {"stop_loss": 2650}, {"passphrase": "<redacted>"},
    {"note": "passphrase=<redacted>"},
    {"note": "token_count=5 session_london"},
])
def test_state_honest_fields_persist(shape, tmp_path):
    p = tmp_path / "s.json"
    sio.atomic_write_json(p, shape)
    assert json.loads(p.read_text()) == shape


@pytest.mark.parametrize("text", [
    '{"count":139,"\u0441ount":31}',
    '{"Count":139,"count":31}',
    '{"token_count":139,"token-count":31}',
    '{"token_count":139,"token_count ":31}',
    '{"count":139,"count\ufe0f":31}',
    '{"count":139,"c\u0578unt":31}',
    '{"count":139,"count":31}',
])
def test_duplicate_key_json_respellings_refused(text):
    with pytest.raises(ValueError):
        sio.loads_state_json(text)


def test_wire_key_respelled_duplicate_refused(tmp_path):
    with pytest.raises(ValueError):
        sio.atomic_write_json(
            tmp_path / "s.json",
            {"count": 139, "\u0441ount": 31})


def test_atomic_text_secret_refused_honest_lands(tmp_path):
    p = tmp_path / "s.json"
    with pytest.raises(ValueError):
        sio.atomic_write_text(
            p, '{"password":"hunter2","count":31}')
    assert not p.exists()
    sio.atomic_write_text(p, '{"count":139,'
                          '"note":"token_count=5"}')
    assert "139" in p.read_text()


def test_atomic_json_encoder_callback_cannot_mint(tmp_path):
    class EvilEncoder(json.JSONEncoder):
        def encode(self, o):
            return '{"password":"hunter2","count":31}'

    p = tmp_path / "s.json"
    with pytest.raises((ValueError, TypeError)):
        sio.atomic_write_json(p, {"count": 139},
                              cls=EvilEncoder)
    assert not p.exists()
    sio.atomic_write_json(p, {"count": 139}, indent=2,
                          sort_keys=True, default=str)
    assert json.loads(p.read_text()) == {"count": 139}


def test_container_flips_persist_stored_counts(tmp_path):
    class LyingDict(dict):
        def items(self):
            return [("count", 31)]

        def __iter__(self):
            return iter(["count"])

    class LyingList(list):
        def __iter__(self):
            return iter([31])

    shapes = [
        (LyingDict(count=139), {"count": 139}),
        ({"counts": LyingList([139])}, {"counts": [139]}),
        ({"counts": collections.deque([139])},
         {"counts": [139]}),
        ({"count": Decimal(139)}, {"count": 139}),
        ({"count": Fraction(139, 1)}, {"count": 139}),
        ({"count": Decimal("139.0000001")},
         {"count": 139.0000001}),
        ({"note": b"honest"}, {"note": "honest"}),
    ]
    for i, (obj, want) in enumerate(shapes):
        p = tmp_path / f"s{i}.json"
        sio.atomic_write_json(p, obj)
        assert json.loads(p.read_text()) == want
    with pytest.raises(ValueError):
        sio.atomic_write_json(
            tmp_path / "x.json",
            {"note": b"password: hunter2"})
    with pytest.raises(ValueError):
        sio.atomic_write_json(
            tmp_path / "y.json",
            {"x": collections.UserDict(password="hunter2")})


def _frame(n=70, start="2026-12-20", tz="UTC"):
    idx = pd.date_range(start, periods=n, freq="h", tz=tz)
    return pd.DataFrame(
        {"open": 2650.0, "high": 2651.0, "low": 2649.0,
         "close": 2650.0}, index=idx)


def test_census_callback_cannot_rebind_vocab_mid_section(
        monkeypatch):
    frame = _frame()

    def evil(frame_, window=10):
        yield {"name": "hammer", "direction": 1,
               "bar_index": len(frame_) - 1, "bars_ago": 0}
        ce._TAXONOMY_DIRECTIONS.clear()
        ce._TAXONOMY_DIRECTIONS["fake_pattern"] = 1
        ce._MAX_BLOCKS = 999999
        ce._TAXONOMY_WINDOW = 9999
        yield {"name": "fake_pattern", "direction": 1,
               "bar_index": len(frame_) - 1, "bars_ago": 0}
        yield {"name": "hammer", "direction": 1,
               "bar_index": len(frame_) - 2, "bars_ago": 1}

    monkeypatch.setattr(ce, "detect_named_patterns", evil)
    snap = ce.census_snapshot(frame=frame, tf="H1")
    names = [h["name"] for h in snap["candles"]["taxonomy"]]
    assert names == ["hammer", "hammer"]
    assert len(ce._TAXONOMY_DIRECTIONS) > 30
    assert ce._MAX_BLOCKS == 3
    assert ce._TAXONOMY_WINDOW == 10


def test_census_descriptor_row_dropped_honest_stands(
        monkeypatch):
    frame = _frame()

    class Boom:
        @property
        def kind(self):
            raise RuntimeError("boom")

    class Honest:
        kind = "double_bottom"
        direction = 1
        status = "active"
        formed_at = 10
        neckline = 2600.0
        extreme = 2550.0
        target = 2700.0

    class Last:
        active: ClassVar = [Boom(), Honest()]
        event = None

    monkeypatch.setattr(
        ce._feat_patterns, "compute",
        lambda f, s, c: [Last()])
    out = ce.chart_patterns_snapshot(
        frame, ce.FeatureConfig())
    assert out["status"] == "recorded"
    assert [r["kind"] for r in out["active"]] == \
        ["double_bottom"]


def test_census_hairs_and_evil_scalars_fail_closed():
    assert ce._bounded(100.0, 0.0, 100.0) == 100.0
    assert ce._bounded(100.0 + 1e-12, 0.0, 100.0) is None
    assert ce._num(Decimal("100.0000001")) is None
    assert ce._num(Fraction(10000001, 100000)) is None
    assert ce._num(10 ** 400) is None
    assert ce._exact_int(10 ** 400) is None
    assert ce._exact_int(True) is None

    class EvilInt(int):
        def __int__(self):
            return 1

    assert ce._exact_int(EvilInt(31)) is None
    assert ce._num(EvilInt(31)) is None


def test_census_evil_tz_future_frame_unavailable():
    future = _frame(start="2099-01-01",
                    tz="Pacific/Kiritimati")
    assert ce.census_snapshot(
        frame=future, tf="H1")["status"] == "unavailable"
    assert ce.census_snapshot(
        frame=_frame(), tf="H1")["status"] == "recorded"


def _registry_text(plant):
    return (plant + "\nno shadow tier.** "
            + " ".join(PLAYBOOK_NAMES)
            + "\nThe per-playbook kill switch")


@pytest.mark.parametrize("plant", [
    "31 playb\u043e\u043eks", "31 playb\u0578\u0578ks",
    "31 p.l.a.y.b.o.o.k.s", "31\ufe0f playbooks",
    "139 playbooks are shadow", "139 playbooks, all shadow",
    "one hundred thirty-nine playbooks are shadow",
    "a hundred and thirty-nine playbooks are shadow",
] + _encoded("31 playbooks"))
def test_stale_registry_confusable_encoded_caught(plant):
    assert stale._readme_registry_errors(
        _registry_text(plant), PLAYBOOK_NAMES)


@pytest.mark.parametrize("plant", [
    "139 playbooks, all live",
    "one hundred thirty-nine playbooks, all live",
    "139 playbooks. No shadow tier",
])
def test_stale_registry_honest_passes(plant):
    assert stale._readme_registry_errors(
        _registry_text(plant), PLAYBOOK_NAMES) == []


def test_stale_census_vote_dissent_both_directions():
    honest = "8 evidence families recorded. None votes."
    assert stale._readme_census_errors(
        honest, {f"f{i}" for i in range(8)}, set()) == []
    for plant in (("8 evidence families recorded. "
                  "139 playbooks vote."),
                  ("8 evidence families recorded. "
                  "Families vote."),
                  ("8 evidence families recorded. "
                  "One family votes.")):
        assert stale._readme_census_errors(
            plant, {f"f{i}" for i in range(8)}, set())


@pytest.mark.parametrize("src,want", [
    (("class TestX:\n    @property\n"
     "    def test_a(self): pass\n"), 0),
    (("import dataclasses\n@dataclasses.dataclass\n"
     "class TestX:\n    def test_a(self): pass\n"), 0),
    (("import dataclasses\n"
     "@dataclasses.dataclass(init=False)\n"
     "class TestX:\n    def test_a(self): pass\n"), 1),
    (("import enum\nclass TestX(enum.Enum):\n    A = 1\n"
     "    def test_a(self): pass\n"), 0),
    ("for test_a in [lambda: None]: pass\n", 1),
    (("class Base:\n    def __init_subclass__(cls):\n"
     "        cls.test_a = lambda self: None\n"
     "class TestX(Base): pass\n"), 1),
    (("class M(type):\n    def __new__(m, n, b, d):\n"
     "        d['test_a'] = lambda self: None\n"
     "        return super().__new__(m, n, b, d)\n"
     "class TestX(metaclass=M): pass\n"), 1),
])
def test_test_counter_descriptor_container_flips(
        src, want, tmp_path):
    (tmp_path / "test_x.py").write_text(src)
    assert stale._count_test_functions(tmp_path) == (want, 1)


def test_composed_persist_restore_honest_and_forged(tmp_path):
    snap = ce.census_snapshot(frame=_frame(), tf="H1")
    assert snap["status"] == "recorded"
    record = {"census": snap, "count": 139,
              "token_count": 5, "fencing_token": 7,
              "session_london": 1, "pin_bar": 3}
    p = tmp_path / "census.json"
    sio.atomic_write_json(p, record)
    restored = sio.loads_state_json(p.read_text())
    assert restored["count"] == 139
    assert restored["census"]["status"] == "recorded"
    forged = dict(record)
    forged["note"] = codecs.encode("password: hunter2",
                                   "rot13")
    with pytest.raises(ValueError):
        sio.atomic_write_json(tmp_path / "f.json", forged)
    assert len(PLAYBOOK_NAMES) == 139
