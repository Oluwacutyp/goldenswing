"""Census14 slice B: stale-numbers guard holes, probe-verified.

Noun-side markdown/HTML dress, invisible characters, deeper
encoding, leet/Caesar/enclosed-letter nouns, new phrasings and
dissent shapes, synonym roster claims on widened surfaces, and
the test counter's over/under-count shapes.  Every planted
claim below is stale (31/138/38 against a 139 registry, census
claims against 8 recorded / 0 voting families) and must be
caught; honest text must stay clean.
"""
from __future__ import annotations

import base64
import urllib.parse

import pytest
import test_stale_numbers as stale

NAMES = [f"pb_{i}" for i in range(139)]
LIST = ("no shadow tier.** " + " ".join(NAMES)
        + " The per-playbook kill switch")


def _registry_errors(claim):
    return stale._readme_registry_errors(
        f"Registry: {claim}\n{LIST}", NAMES)


def _assert_registry_caught(claim):
    assert _registry_errors(claim), claim


# --- 1a. Noun-side markdown / HTML dress ---------------------

@pytest.mark.parametrize("claim", [
    "31 **playbooks** are live",
    "31 `playbooks` are live",
    "31 [playbooks](https://example.invalid) are live",
    "31 <b>playbooks</b> are live",
    "31 <em>playbooks</em> are live",
    "<b>31</b> playbooks are live",
    "**31** playbooks are live",
    "31 <!-- note --> playbooks are live",
    "31 <!--x-->playbooks are live",
    "31 /* note */ playbooks are live",
    "31 // note\nplaybooks are live",
    "31 **live** playbooks are live",
    "31 <b>live</b> playbooks are live",
])
def test_noun_side_dress_caught(claim):
    _assert_registry_caught(claim)


# --- 1b. Invisible characters in count / noun / test phrase --

INVISIBLE = ["\u00ad", "\u200e", "\u200f", "\u2061", "\u180e",
             "\u3164", "\u2800", "\u061c", "\U000e0061",
             "\U000e0001", "\u034f", "\u115f", "\uffa0"]


@pytest.mark.parametrize("ch", INVISIBLE)
def test_invisible_in_noun_caught(ch):
    _assert_registry_caught(f"31 play{ch}books are live")
    _assert_registry_caught(f"31{ch} playbooks are live")
    _assert_registry_caught(f"3{ch}1 playbooks are live")


@pytest.mark.parametrize("ch", INVISIBLE)
def test_invisible_in_test_functions_caught(ch):
    text = f"(31 test{ch}functions in 9 files)"
    assert stale._readme_test_count_errors(text, 20402, 1320)
    text = f"(31 test func{ch}tions in 9 files)"
    assert stale._readme_test_count_errors(text, 20402, 1320)


# --- 1c. Encoding depth --------------------------------------

def _pct(text, rounds):
    for _ in range(rounds):
        text = urllib.parse.quote(text, safe="")
    return text


def test_percent_encoding_depth_caught():
    _assert_registry_caught(_pct("31 playbooks are live", 4))
    _assert_registry_caught(_pct("31 playbooks are live", 6))


def test_double_entity_caught():
    # &amp;#51; -> &#51; -> 3 ; &amp;#x70; -> p
    _assert_registry_caught(
        "&amp;#51;&amp;#49; playbooks are live")
    _assert_registry_caught(
        "31 &amp;#112;laybooks are live")


def test_double_base64_caught():
    once = base64.b64encode(b"31 playbooks are live")
    twice = base64.b64encode(once).decode()
    _assert_registry_caught(f"{twice} are live")
    count = base64.b64encode(
        base64.b64encode(b"31")).decode()
    _assert_registry_caught(f"{count} playbooks are live")


def test_mime_wrapped_base64_caught():
    raw = base64.b64encode(
        b"31 playbooks are live on demo today").decode()
    wrapped = "\n".join(
        raw[i:i + 8] for i in range(0, len(raw), 8))
    _assert_registry_caught(wrapped)
    crlf = "\r\n".join(
        raw[i:i + 12] for i in range(0, len(raw), 12))
    _assert_registry_caught(crlf)


def test_base85_ascii85_caught():
    phrase = b"31 playbooks are live"
    _assert_registry_caught(
        base64.b85encode(phrase).decode())
    _assert_registry_caught(
        base64.a85encode(phrase).decode())
    _assert_registry_caught(
        base64.a85encode(phrase, adobe=True).decode())
    count = base64.b85encode(b"31").decode()
    _assert_registry_caught(f"{count} playbooks are live")


# --- 1d. Leet / Caesar / enclosed letters / mixed roman ------

@pytest.mark.parametrize("claim", [
    "31 pl4yb00ks are live",
    "31 pl4ybooks are live",
    "31 playb00ks are live",
    "31 p14yb00k5 are live",
    "31 qmbzcpplt are live",      # Caesar +1 noun
    "31 okzxannjr are live",      # Caesar -1 noun
    # squared / parenthesized / negative-squared letters
    "31 " + "".join(chr(0x1F170 + ord(c) - 97)
                    for c in "playbooks") + " are live",
    "31 " + "".join(chr(0x249C + ord(c) - 97)
                    for c in "playbooks") + " are live",
    "31 " + "".join(chr(0x1F150 + ord(c) - 97)
                    for c in "playbooks") + " are live",
    "Xxxi playbooks are live",    # mixed-case roman 31
    "xXXI playbooks are live",
    "XxXi playbooks are live",
])
def test_respelled_noun_caught(claim):
    _assert_registry_caught(claim)


# --- 1e. Phrasing --------------------------------------------

@pytest.mark.parametrize("claim", [
    "playbooks is 31 in total",
    "playbooks are 31 in total",
    "playbooks: is 31",
    "31 of the playbooks are live",
    "31 of our playbooks are live",
    "31 out of the playbooks are live",
    "31 play-\nbooks are live",
    "31 play\u00ad\nbooks are live",
    "thirty-one of the playbooks are live",
])
def test_phrasing_caught(claim):
    _assert_registry_caught(claim)


# --- 1f. Dissent ---------------------------------------------

@pytest.mark.parametrize("claim", [
    "139 playbooks never trade",
    "139 playbooks do not trade",
    "139 playbooks don't trade",
    "playbooks are shadow",
    "playbooks all shadow",
    "playbooks are all shadow",
    "139 playbooks, all shadow",
    "playbooks never vote",
    "playbooks do not vote",
    "the playbooks are recorded-only",
])
def test_registry_dissent_caught(claim):
    _assert_registry_caught(claim)


def test_honest_negation_not_dissent():
    assert _registry_errors(
        "139 playbooks are live, no shadow tier, "
        "not shadow, never recorded-only") == []


RECORDED = {f"fam_{i}": "reason" for i in range(8)}
HONEST_CENSUS = ("8 evidence families recorded. "
                 "None votes in the judgment today.")


def _census_errors(text, recorded=RECORDED, voting=()):
    return stale._readme_census_errors(text, recorded, voting)


@pytest.mark.parametrize("claim", [
    "no votes cast",
    "no vote is cast",
    "families shadow",
    "families all shadow",
    "0 voting families",
    "no voting families",
    "zero voting families",
    "voting families: none",
    "votes: none",
    "0 votes cast",
])
def test_census_inverse_dissent_caught(claim):
    # A voting family exists: the inverse claim is stale.
    assert _census_errors(
        f"8 evidence families recorded. {claim}.",
        voting=["fam_0"]), claim


@pytest.mark.parametrize("claim", [
    "31 census families recorded",
    "31 recorded families",
    "31 census reads recorded",
    "31 voters in the judgment",
    "31 voting families",
    "voting enabled",
    "voting is enabled",
    "31 census votes",
    "census votes: 31",
    "31 families vote",
])
def test_census_forward_claim_caught(claim):
    assert _census_errors(f"{HONEST_CENSUS} {claim}."), claim


def test_honest_census_clean():
    assert _census_errors(HONEST_CENSUS) == []


# --- 1g. Test-count synonym nouns ----------------------------

@pytest.mark.parametrize("noun", [
    "suites", "modules", "classes", "methods",
    "pytest tests", "collected tests", "items",
    "test items", "collected items",
])
def test_test_synonym_nouns_caught(noun):
    text = f"the suite carries 31 {noun} in total"
    assert stale._readme_test_count_errors(
        text, 20402, 1320), noun
    text = f"{noun} is 31 in total"
    assert stale._readme_test_count_errors(
        text, 20402, 1320), noun


# --- 2. Surfaces: synonym roster claims + widened tree -------

def _surface_hits(tmp_path, rel, text):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return stale._stale_count_hits([path], tmp_path)


@pytest.mark.parametrize("noun", [
    "strategies", "setups", "systems", "roster entries",
    "algorithms", "detectors", "signals", "entries",
])
def test_surface_synonym_roster_scale_caught(tmp_path, noun):
    hits = _surface_hits(
        tmp_path, "docs/x.md", f"138 {noun} are live")
    assert hits, noun


def test_surface_spelled_synonym_caught(tmp_path):
    assert _surface_hits(
        tmp_path, "docs/x.md",
        "thirty-eight strategies are live")
    assert _surface_hits(
        tmp_path, "docs/x.md",
        "one hundred thirty-eight strategies are live")


def test_surface_honest_synonym_clean(tmp_path):
    assert _surface_hits(
        tmp_path, "docs/x.md",
        "139 strategies are live; 3 setups measured") == []


def test_surface_enumeration_widened():
    surfaces = stale._current_surfaces(stale.ROOT)
    rel = {str(p.relative_to(stale.ROOT)) for p in surfaces}
    assert any(r.startswith("specs/") and r.endswith(".md")
               for r in rel)
    assert any(r.startswith("goldenswing/")
               and r.endswith(".md") for r in rel)
    assert any(r.startswith("gs-core/") and r.endswith(".md")
               for r in rel)
    assert any(r.startswith("scripts/") and r.count("/") >= 2
               and r.endswith(".py") for r in rel) or \
        len([r for r in rel if r.startswith("scripts/")]) > 1
    assert "pyproject.toml" in rel


def test_widened_surfaces_honest_tree_clean():
    surfaces = stale._current_surfaces(stale.ROOT)
    assert stale._stale_count_hits(surfaces, stale.ROOT) == []


# --- 3. Counter over/under-count -----------------------------

def _count(tmp_path, files):
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text)
    return stale._count_test_functions(tmp_path)[0]


@pytest.mark.parametrize("src,expected", [
    # module __test__ = False, every assignment shape
    ("__test__: bool = False\ndef test_a(): pass\n", 0),
    ("__test__, _x = False, 1\ndef test_a(): pass\n", 0),
    (("import sys\nsetattr(sys.modules[__name__], "
     "'__test__', False)\ndef test_a(): pass\n"), 0),
    (("__test__ = True\n__test__ &= False\n"
     "def test_a(): pass\n"), 0),
    (("__test__ = True\n__test__ -= True\n"
     "def test_a(): pass\n"), 0),
    # class __test__ = False shapes
    (("class TestA:\n    __test__: bool = False\n"
     "    def test_a(self): pass\n"), 0),
    (("class TestA:\n    __test__, _x = False, 1\n"
     "    def test_a(self): pass\n"), 0),
    (("class TestA:\n    def test_a(self): pass\n"
     "setattr(TestA, '__test__', False)\n"), 0),
    (("class TestA:\n    __test__ = True\n"
     "    __test__ &= False\n"
     "    def test_a(self): pass\n"), 0),
    # dead bodies
    ("if 0:\n    def test_a(): pass\n", 0),
    (("if False:\n    def test_a(): pass\n"
     "else:\n    def test_b(): pass\n"), 1),
    ("while False:\n    def test_a(): pass\n", 0),
    ("while 0:\n    def test_a(): pass\n", 0),
    ("for _i in []:\n    def test_a(): pass\n", 0),
    ("for _i in range(0):\n    def test_a(): pass\n", 0),
    (("for _i in ():\n    def test_a(): pass\nelse:\n"
     "    def test_b(): pass\n"), 1),
    # TYPE_CHECKING attribute form
    (("import typing\nif typing.TYPE_CHECKING:\n"
     "    def test_a(): pass\n"), 0),
    (("import typing as t\nif t.TYPE_CHECKING:\n"
     "    def test_a(): pass\nelse:\n"
     "    def test_b(): pass\n"), 1),
    (("from typing import TYPE_CHECKING\n"
     "if not TYPE_CHECKING:\n    def test_a(): pass\n"), 1),
    # del / delattr / rebind class test attrs
    (("class TestA:\n    def test_a(self): pass\n"
     "    def test_b(self): pass\ndel TestA.test_a\n"), 1),
    (("class TestA:\n    def test_a(self): pass\n"
     "delattr(TestA, 'test_a')\n"), 0),
    (("class TestA:\n    def test_a(self): pass\n"
     "TestA.test_a = None\n"), 0),
    (("class TestA:\n    def test_a(self): pass\n"
     "TestA.test_b = lambda self: None\n"), 2),
    # undercount shapes
    ("match 1:\n    case 1:\n        def test_a(): pass\n", 1),
    (("match 1:\n    case _:\n        class TestA:\n"
     "            def test_a(self): pass\n"), 1),
    ("if (test_a := lambda: None):\n    pass\n", 1),
    ("_x = (test_a := lambda: None)\n", 1),
    (("for test_a, test_b in [(lambda: None, "
     "lambda: None)]:\n    pass\n"), 2),
    (("import contextlib\nwith contextlib.nullcontext("
     "lambda: None) as test_a:\n    pass\n"), 1),
    (("with open(__file__) as (test_a, test_b):\n"
     "    pass\n"), 2),
    (("def _f(): pass\nTestB = type('TestB', (), "
     "{**{'test_a': _f}})\n"), 1),
    (("def _f(): pass\nTestB = type('TestB', (), "
     "dict(test_a=_f))\n"), 1),
    (("def _f(): pass\nTestB = type('TestB', (), "
     "{'test_b': _f, **{'test_a': _f}})\n"), 2),
    ("def _f(): pass\nglobals().__setitem__('test_a', _f)\n",
     1),
    (("def _f(): pass\nimport sys\n"
     "sys.modules[__name__].test_a = _f\n"), 1),
    (("def _f(): pass\nimport sys\n"
     "setattr(sys.modules[__name__], 'test_a', _f)\n"), 1),
    # nested inherited: nested Test class inherited by subclass
    (("class TestBase:\n    class TestInner:\n"
     "        def test_a(self): pass\n"
     "class TestChild(TestBase):\n"
     "    def test_b(self): pass\n"), 3),
    # nested sibling base
    (("class Outer:\n    class Base:\n"
     "        def test_a(self): pass\n"
     "    class TestChild(Base):\n"
     "        def test_b(self): pass\n"), 0),
    (("class TestOuter:\n    class Base:\n"
     "        def test_a(self): pass\n"
     "    class TestChild(Base):\n"
     "        def test_b(self): pass\n"), 2),
    (("class Outer:\n    class Base:\n"
     "        def test_a(self): pass\n"
     "class TestChild(Outer.Base):\n"
     "    def test_b(self): pass\n"), 2),
    # TestCase alias with explicit __init__
    (("from unittest import TestCase as TC\n"
     "class TestA(TC):\n    def __init__(self): pass\n"
     "    def test_a(self): pass\n"), 1),
    (("import unittest as ut\n"
     "class TestA(ut.TestCase):\n"
     "    def __init__(self): pass\n"
     "    def test_a(self): pass\n"), 1),
    # exec / compile non-literal
    ("exec('def test_' + 'a(): pass')\n", 1),
    ("_code = 'def test_a(): pass'\nexec(_code)\n", 1),
    ("exec(compile('def test_a(): pass', '<s>', 'exec'))\n",
     1),
    (("_c = compile('def test_a(): pass', '<s>', 'exec')\n"
     "exec(_c)\n"), 1),
])
def test_counter_shapes(tmp_path, src, expected):
    assert _count(tmp_path, {"test_x.py": src}) == expected, src


def test_counter_bom_file(tmp_path):
    assert _count(tmp_path, {
        "test_x.py": b"\xef\xbb\xbfdef test_a(): pass\n"}) == 1


def test_counter_collect_ignore(tmp_path):
    files = {
        "conftest.py": "collect_ignore = ['test_skip.py']\n",
        "test_skip.py": "def test_a(): pass\n",
        "test_keep.py": "def test_b(): pass\n",
    }
    assert _count(tmp_path, files) == 1


def test_counter_collect_ignore_glob(tmp_path):
    files = {
        "conftest.py":
            "collect_ignore_glob = ['test_skip_*.py']\n",
        "test_skip_one.py": "def test_a(): pass\n",
        "test_keep.py": "def test_b(): pass\n",
    }
    assert _count(tmp_path, files) == 1


def test_counter_collect_ignore_subdir(tmp_path):
    files = {
        "sub/conftest.py":
            "collect_ignore = ['test_skip.py']\n",
        "sub/test_skip.py": "def test_a(): pass\n",
        "test_skip.py": "def test_b(): pass\n",
    }
    assert _count(tmp_path, files) == 1


# --- 4. Uniqueness + exact types -----------------------------

def test_duplicate_registry_name_caught():
    names = NAMES + [NAMES[0]]
    text = ("Registry: 140 playbooks\nno shadow tier.** "
            + " ".join(names)
            + " The per-playbook kill switch")
    assert stale._readme_registry_errors(text, names)


class _EvilStr(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


def test_evil_str_registry_name_caught():
    names = NAMES[:-1] + [_EvilStr("not_a_playbook")]
    text = ("Registry: 139 playbooks\nno shadow tier.** "
            + " ".join(NAMES)
            + " The per-playbook kill switch")
    assert stale._readme_registry_errors(text, names)


def test_census_duplicate_entries_caught():
    recorded = [f"fam_{i}" for i in range(8)] + ["fam_0"]
    assert _census_errors(HONEST_CENSUS, recorded=recorded)
    assert _census_errors(
        HONEST_CENSUS, voting=["fam_x", "fam_x"])


def test_census_evil_str_caught():
    recorded = {f"fam_{i}": "r" for i in range(7)}
    recorded[_EvilStr("fam_7")] = "r"
    assert _census_errors(HONEST_CENSUS, recorded=recorded)


def test_family_word_normalized_duplicates_caught(monkeypatch):
    words = {f"fam_{i}": f"plain words {i}" for i in range(8)}
    words["fam_1"] = "Plain\u00a0Words 0"
    monkeypatch.setattr(stale, "_FAMILY_WORDS", words)
    monkeypatch.setattr(
        stale, "RECORDED_ONLY_REASONS", RECORDED)
    monkeypatch.setattr(stale, "CENSUS_READ_NAMES", ())
    assert stale._family_word_errors()
    words["fam_1"] = "  plain   words 0 "
    assert stale._family_word_errors()


# --- 5. README re-read, not import snapshot ------------------

def test_readme_reread_not_snapshot(tmp_path, monkeypatch):
    honest = (stale.ROOT / "README.md").read_text()
    (tmp_path / "README.md").write_text(honest)
    monkeypatch.setattr(stale, "ROOT", tmp_path)
    monkeypatch.setattr(stale, "README", "stale snapshot")
    # Honest file on disk passes despite the poisoned snapshot.
    stale.test_readme_registry_count_and_list_match_registry()
    # Invisible mutation after import is seen on re-read.
    (tmp_path / "README.md").write_text(
        honest.replace("139 playbooks", "31 playbooks", 1))
    with pytest.raises(AssertionError):
        stale.test_readme_registry_count_and_list_match_registry()
