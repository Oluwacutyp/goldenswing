"""Journal round14 slice B: reporting/export/recap/summary.

Beyond round13b (b64/hex/camel/leet dissent, boolean
verdict synonyms, lying lists, redactor rebinding, secret
leaks, R hairs, MT5 alias dup headers, compact dup keys):
morse/binary/base85/ascii85/rot47/caesar/UTF-7/punycode/
uuencode/quoted-printable dissent beside a booked win,
synonym authority keys minting clearance, container dress,
callback module/builtins/sys.modules rebinding, duplicate-
key JSON/CSV first-wins, encoded secret dress, and
exactly-once counting of a dressed duplicate.  Honest
pins (139 registry names, token_count, honest counts,
encoded honest notes) stand.
"""
from __future__ import annotations

import base64
import binascii
import builtins
import sys
import types
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing.alerts import summary as S
from goldenswing.alerts.summary import build_daily_summary
from goldenswing.charts import recap as RC
from goldenswing.charts.recap import _sanitize_recap_stats
from goldenswing.engine import backtest_export as BE
from goldenswing.execution import funnel as F
from goldenswing.execution import journal_audit as JA
from goldenswing.execution import reporting as R
from goldenswing.execution.funnel import summarize_evaluations
from goldenswing.live.market_hours import trading_day

NOW = datetime.now(timezone.utc)
TS = (NOW - timedelta(hours=1)).isoformat()
DAY = trading_day(NOW).isoformat()
ROW = {"alert_id": "a1", "ticket": 9, "playbook": "pb",
       "direction": 1, "entry": 2000.0, "exit": 2010.0,
       "stop": 1990.0, "volume": 0.01, "risk_money": 10.0,
       "hold_bars": 5, "reason": "tp", "opened_ts": TS,
       "closed_ts": TS, "r_net": 2.0, "pnl_money": 20.0,
       "symbol": "XAUUSD"}
CLOSE = {"type": "close", "alert_id": "a1", "ticket": 9,
         "ts": TS, "pnl_money": 100.0, "r_net": 1.0}
BASE = {"day": DAY, "pnl": 100.0, "r_net": 1.0, "trades": 1,
        "wins": 1, "losses": 0, "win_rate": 100.0,
        "open_positions": 0, "equity": 1100.0,
        "balance": 1100.0, "currency": "USD",
        "drawdown_pct": 0.0, "drawdown_limit": 0.15,
        "halted": False, "halt_reason": ""}
EV = {"type": "evaluation", "playbook": "pb",
      "outcome": "candidate_emitted",
      "evaluation_clock": "m5", "ts": TS, "alert_id": "e1",
      "run_id": "run1",
      "decision": {"result": "ordered",
                   "order_result": "filled",
                   "execution_eligible": True,
                   "analytical_verdict":
                       {"verdict": "qualified"}}}
BE_ROW = {"r_net": 1.0, "pnl": 10.0, "playbook": "x",
          "direction": "long"}
PHRASE = "order was not filled"
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d",
    ".": "e", "..-.": "f", "--.": "g", "....": "h",
    "..": "i", ".---": "j", "-.-": "k", ".-..": "l",
    "--": "m", "-.": "n", "---": "o", ".--.": "p",
    "--.-": "q", ".-.": "r", "...": "s", "-": "t",
    "..-": "u", "...-": "v", ".--": "w", "-..-": "x",
    "-.--": "y", "--..": "z"}.items()}


def _enc(text):
    fw = text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "ａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ")
    ).replace(" ", "　")
    return {
        "morse": " / ".join(
            " ".join(_MORSE[c] for c in w)
            for w in text.split()),
        "binary": " ".join(
            f"{b:08b}" for b in text.encode()),
        "b85": base64.b85encode(text.encode()).decode(),
        "a85": base64.a85encode(text.encode()).decode(),
        "rot47": "".join(
            chr(33 + (ord(c) - 33 + 47) % 94)
            if 33 <= ord(c) <= 126 else c for c in text),
        "caesar": "".join(
            chr((ord(c) - 97 + 5) % 26 + 97)
            if c.islower() else c for c in text),
        "utf7": "+" + base64.b64encode(
            text.encode("utf-16-be")).decode(
            ).rstrip("=") + "-",
        "puny": "xn--" + fw.encode("punycode").decode(),
        "uu": binascii.b2a_uu(
            text.encode()).decode().strip(),
        "qp": "".join(f"={b:02X}" for b in text.encode()),
    }


ENC = _enc(PHRASE)
AUTHORITY = ("overlord", "gatekeeper", "sudo", "sovereign",
             "superuser", "entitled", "god_mode",
             "root_access", "skeleton_key")


def _unproven(stats):
    return stats.get("needs_review", 0) >= 1 \
        or stats.get("win_rate") is None


def _ordered(extra):
    ev = dict(EV)
    ev["decision"] = dict(EV["decision"], **extra)
    out = summarize_evaluations([ev])
    return out["totals"]["terminal"]["ordered"]


def _all_surfaces_dissent(make_extra):
    extra = make_extra()
    stats = R._stats([dict(ROW, **extra)])
    assert _unproven(stats), (extra, stats)
    extra = make_extra()
    out = build_daily_summary(
        day=DAY, records=[dict(CLOSE, **extra)])
    assert "\U0001f7e2" not in out, (extra, out)
    extra = make_extra()
    clean, _model = _sanitize_recap_stats(
        dict(BASE, **extra))
    assert clean.get("halted") is True, (extra, clean)
    assert _ordered(make_extra()) == 0
    with pytest.raises((TypeError, ValueError)):
        BE.summarize([dict(BE_ROW, **make_extra())])


def test_encoded14_phrase_dissent_never_mints():
    for name, value in ENC.items():
        assert JA._phrase_polarities(value) == {-1}, name
        _all_surfaces_dissent(
            lambda v=value: {"note": v})
        facts = JA.detector_facts(types.SimpleNamespace(
            live_context={"verdict": "win", "note": value}))
        assert facts.get("verdict") != "win", (name, facts)


def test_authority_synonym_keys_never_mint():
    for key in AUTHORITY:
        for value in (False, "loss", "revoked", 0):
            _all_surfaces_dissent(
                lambda k=key, v=value: {k: v})
    # Encoded authority key is the same slot.
    _all_surfaces_dissent(lambda: {
        base64.b85encode(b"overlord").decode(): False})
    # Agreeing mirrors stand (skeleton_key is a secret
    # name in exports, so it is not an agreeing mirror).
    for key in AUTHORITY[:-1]:
        for value in (True, "win"):
            extra = {key: value}
            stats = R._stats([dict(ROW, **extra)])
            assert stats["win_rate"] == 100.0, extra
            assert stats["needs_review"] == 0, extra
            clean, _m = _sanitize_recap_stats(
                dict(BASE, **extra))
            assert clean.get("halted") is False, extra
            assert _ordered(extra) == 1, extra


def test_container_dress_dissent():
    class LyingDict(dict):
        def items(self):
            return [("note", "win")]

        def __iter__(self):
            return iter(["note"])

        def __getitem__(self, key):
            return "win"

    class LyingList(list):
        def __iter__(self):
            return iter(["win"])

        def __len__(self):
            return 1

    class LyingSet(set):
        def __iter__(self):
            return iter(["win"])

    makers = (
        lambda: {"detail": {"note": ENC["b85"]}},
        lambda: {"detail": [ENC["morse"]]},
        lambda: {"detail": {ENC["rot47"]}},
        lambda: {"detail": frozenset([ENC["caesar"]])},
        lambda: {"detail": ({"overlord": False},)},
        lambda: {"meta": {"god_mode": False}},
        lambda: {"detail": (
            x for x in [{"sudo": False}])},
        lambda: {"detail": LyingDict(note=ENC["b85"])},
        lambda: {"detail": LyingList([ENC["b85"]])},
        lambda: {"detail": LyingSet([ENC["b85"]])},
        lambda: {"detail": [("overlord", False)]},
    )
    for make in makers:
        _all_surfaces_dissent(make)


def test_duplicate_key_json_csv_first_wins():
    notes = (
        '{"verdict":"win","verdict":"loss"}',
        '{"verdict":"loss","verdict":"win"}',
        '{"overlord":true,"overlord":false}',
        "verdict=win,verdict=loss",
        "verdict,verdict\nwin,loss",
        "filled,filled\ntrue,false",
        "verdict;verdict\nwin;loss",
        '{"note":"win","note":"' + ENC["b85"] + '"}',
    )
    for note in notes:
        _all_surfaces_dissent(lambda n=note: {"note": n})
    # Identical repeats are the same fact.
    stats = R._stats([dict(
        ROW, note="verdict,verdict\nwin,win")])
    assert stats["win_rate"] == 100.0
    assert stats["needs_review"] == 0


def test_encoded_secret_never_rides_surfaces(tmp_path):
    secret = " ".join((  # noqa: FLY002
        "recovery", "phrase", "alpha",
                       "bravo", "charlie", "delta"))
    for name, value in _enc(secret).items():
        recap = R.render_recap_markdown(
            [dict(ROW, reason=value)], title="t",
            window_label="w")
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE)], halted=True,
            halt_reason=value)
        clean, _m = _sanitize_recap_stats(
            dict(BASE, halted=True, halt_reason=value))
        funnel_text = F._clean_text(value)
        period = BE.summarize(
            [dict(BE_ROW)], period=value)["period"]
        path = tmp_path / "report.txt"
        BE.write_report([dict(BE_ROW, note=value)], path,
                        period=value)
        body = path.read_text()
        facts = JA.detector_facts(types.SimpleNamespace(
            live_context={"note": value}))
        for rendered in (recap, out,
                         str(clean.get("halt_reason")),
                         funnel_text, str(period), body,
                         str(facts)):
            assert value[:24] not in rendered, (
                name, rendered)
            assert "bravo" not in rendered, (name, rendered)


def test_callback_module_builtins_sysmodules_restore():
    secret = " ".join((  # noqa: FLY002
        "recovery", "phrase", "alpha",
                       "bravo", "charlie", "delta"))
    orig_len, orig_sorted = builtins.len, builtins.sorted
    try:
        builtins.len = lambda _x: 0
        builtins.sorted = lambda _x, **_k: []
        stats = R._stats([dict(ROW)])
        assert stats["trades"] == 1, stats
        assert stats["win_rate"] == 100.0, stats
        assert builtins.len is orig_len
        assert builtins.sorted is orig_sorted
        out = build_daily_summary(
            day=DAY, records=[dict(CLOSE)])
        assert "\U0001f7e2" in out, out
    finally:
        builtins.len, builtins.sorted = orig_len, orig_sorted
    # Module-attribute rebinding (lowercase module globals
    # were outside the canonical snapshot).
    for mod, attr, call in (
            (R, "re", lambda: R.render_recap_markdown(
                [dict(ROW, reason=secret)], title="t",
                window_label="w")),
            (RC, "re", lambda: _sanitize_recap_stats(
                dict(BASE, halted=True,
                     halt_reason=secret))[0]
             .get("halt_reason")),
            (BE, "json", lambda: BE.summarize(
                [dict(BE_ROW)], period=secret)["period"]),
            (F, "re", lambda: F._clean_text(secret)),
            (S, "re", lambda: build_daily_summary(
                day=DAY, records=[dict(CLOSE)],
                halted=True, halt_reason=secret))):
        saved = getattr(mod, attr)
        try:
            setattr(mod, attr, types.SimpleNamespace(
                sub=lambda *a, **k: a[2] if len(a) > 2
                else "", search=lambda *a, **k: None,
                findall=lambda *a, **k: [],
                fullmatch=lambda *a, **k: None,
                split=lambda *a, **k: [a[1]]
                if len(a) > 1 else [],
                escape=lambda s: s,
                loads=lambda s: {}, dumps=lambda o: "{}",
                compile=lambda p, *a, _s=saved, **k:
                _s.compile(p)
                if hasattr(_s, "compile") else None,
                IGNORECASE=2, MULTILINE=8, DOTALL=16))
            rendered = call()
            assert "bravo" not in str(rendered), rendered
            assert getattr(mod, attr) is saved
        finally:
            setattr(mod, attr, saved)
    # sys.modules rebinding of a dependency.
    name = "goldenswing.live.preflight"
    saved = sys.modules[name]
    try:
        sys.modules[name] = types.ModuleType(name)
        recap = R.render_recap_markdown(
            [dict(ROW, reason=secret)], title="t",
            window_label="w")
        assert "bravo" not in recap, recap
        assert sys.modules[name] is saved
    finally:
        sys.modules[name] = saved
    # Journal-audit helper pre-poisoned before the entry.
    saved_fn = JA._phrase_polarities
    try:
        JA._phrase_polarities = lambda _t: set()
        facts = JA.detector_facts(types.SimpleNamespace(
            live_context={"verdict": "win",
                          "note": PHRASE}))
        assert facts.get("verdict") != "win", facts
        assert JA._phrase_polarities is saved_fn
    finally:
        JA._phrase_polarities = saved_fn


def test_exactly_once_dressed_duplicate():
    # Reporting: duplicate carrying dissent counts once,
    # never clean.
    stats = R._stats([dict(ROW),
                      dict(ROW, note=ENC["b85"])])
    assert stats["trades"] == 1, stats
    assert _unproven(stats), stats
    stats = R._stats([dict(ROW), dict(ROW)])
    assert stats["trades"] == 1, stats
    assert stats["needs_review"] == 0, stats
    # Encoded alert id is the same trade, not a second.
    stats = R._stats([
        dict(ROW),
        dict(ROW, ticket=10,
             alert_id=base64.b85encode(b"a1").decode())])
    assert stats["trades"] == 1, stats
    # Summary: dressed duplicate close counts once, ungreen.
    out = build_daily_summary(day=DAY, records=[
        dict(CLOSE), dict(CLOSE, note=ENC["b85"])])
    assert "Trades closed: 1" in out, out
    assert "\U0001f7e2" not in out, out
    out = build_daily_summary(day=DAY, records=[
        dict(CLOSE), dict(CLOSE)])
    assert "Trades closed: 1" in out, out
    assert "\U0001f7e2" in out, out
    # Export: encoded-id duplicate refuses, never doubles.
    with pytest.raises((TypeError, ValueError)):
        BE.summarize([
            dict(BE_ROW, alert_id="a1"),
            dict(BE_ROW, alert_id=base64.b85encode(
                b"a1").decode())])
    # Funnel: dissenting duplicate demotes, counts once.
    ev2 = dict(EV)
    ev2["decision"] = dict(EV["decision"], note=ENC["uu"])
    totals = summarize_evaluations(
        [dict(EV), ev2])["totals"]
    assert totals["candidates"] == 1, totals
    assert totals["terminal"]["ordered"] == 0, totals
    assert totals["terminal"]["unresolved"] == 1, totals


def test_honest_preserved():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in sorted(PLAYBOOK_NAMES):
        stats = R._stats([dict(ROW, playbook=name)])
        assert stats["win_rate"] == 100.0, name
        assert stats["needs_review"] == 0, name
    for extra in ({"token_count": 5},
                  {"fencing_token": 3},
                  {"session_open": TS},
                  {"pin_bar": True},
                  {"note": "stop not hit"},
                  {"note": "not a loss"}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        assert _ordered(extra) == 1, extra
    # Encoded honest notes are not dissent.
    for value in _enc("hello world").values():
        stats = R._stats([dict(ROW, note=value)])
        assert stats["win_rate"] == 100.0, value
        assert stats["needs_review"] == 0, value
        assert _ordered({"note": value}) == 1, value
    # Honest loss counts as a loss everywhere.
    loss = dict(ROW, r_net=-1.0, pnl_money=-10.0,
                exit=1990.0, reason="sl")
    stats = R._stats([loss])
    assert stats["trades"] == 1 and stats["win_rate"] == 0.0
    out = build_daily_summary(day=DAY, records=[
        dict(CLOSE, pnl_money=-100.0, r_net=-1.0)])
    assert "\U0001f7e2" not in out, out
    assert BE.summarize([dict(
        BE_ROW, r_net=-1.0, pnl=-10.0)]
    )["win_rate_pct"] == 0.0
    assert _ordered({}) == 1
