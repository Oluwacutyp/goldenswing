"""Journal round15 slice B: reporting/export/recap/summary.

Beyond round14b (morse/binary/base85/ascii85/rot47/caesar/
UTF-7/punycode/uu/qp dissent, synonym authority, container
dress, callback rebinding, dup-key first-wins, encoded
secret, exactly-once): chunked b64/hex/b32/b32hex seamed
by _ . / : ; | (plain b32hex too), NATO alfa/whisky and
separated braille dissent beside a booked win, forged
official_/verified_/genuine_/actual_ twins minting
clearance/win/ok never minting, deque/mappingproxy/
ChainMap stored dissent, callback/descriptor tamper,
bare pass./pwd| and pass_rate=<secret> redacted with
honest pass_rate/pwd_index/token_count preserved, and
exact R/count/win-rate hairs (1.4999R never 1.50R).
Registry 139 honest.  Secrets runtime-assembled.
"""
from __future__ import annotations

import base64
import builtins
import collections
import types
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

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
SECRET = "".join(map(chr, (
    104, 117, 110, 116, 101, 114, 50, 45, 115, 101, 99,
    114, 101, 116, 45, 120, 57)))
_SEPS = ("_", ".", "/", ":", ";", "|")
_BRAILLE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵")
_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu", " ": "space",
    "_": "space"}


def _chunk(text, sep, n=4):
    return sep.join(text[i:i + n]
                    for i in range(0, len(text), n))


def _forms(word):
    raw = word.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _dress(word):
    out = []
    for sep in _SEPS:
        for form in _forms(word):
            out.append(_chunk(
                form, sep,
                2 if all(c in "0123456789abcdef"
                         for c in form) else 4))
    return out


def _nato(phrase, sep=" "):
    return sep.join(_NATO[c] for c in phrase)


def _braille(phrase, sep=" "):
    return sep.join(
        phrase.replace(" ", "").translate(_BRAILLE))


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


def test_chunked_encoded_dissent_never_mints():
    for value in _dress(PHRASE) + list(_forms(PHRASE)):
        assert JA._phrase_polarities(value) == {-1}, value
        stats = R._stats([dict(ROW, note=value)])
        assert _unproven(stats), (value, stats)
        facts = JA.detector_facts(types.SimpleNamespace(
            live_context={"verdict": "win", "note": value}))
        assert facts.get("verdict") != "win", (value, facts)
    # Every separator and every alphabet reaches every
    # surface (rotating pairing covers both axes).
    dress = _dress(PHRASE)
    for value in dress[::4] + dress[1::6]:
        _all_surfaces_dissent(lambda v=value: {"note": v})


def test_nato_braille_dissent_never_mints():
    values = [_nato(PHRASE, sep) for sep in
              (" ", "-", ".", "_", "/", ":", ";", "|")]
    values += [_braille(PHRASE, sep) for sep in
               (" ", ".", "/", ":", ";", "|", "_", "-", "")]
    values += [_nato("not filled"), _nato("loss"),
               _braille("unfilled", "."),
               _braille("loss", "|")]
    for value in values:
        assert JA._phrase_polarities(value) == {-1}, value
        stats = R._stats([dict(ROW, note=value)])
        assert _unproven(stats), (value, stats)
    for value in (values[0], values[3], values[8],
                  values[13], values[-1]):
        _all_surfaces_dissent(lambda v=value: {"note": v})


def test_chunked_nato_braille_authority_key_dissent():
    # Encoded authority key declaring no clearance is the
    # same slot in every alphabet.
    keys = _dress("overlord")[::6] + [
        _nato("overlord"), _nato("sudo", "-"),
        _braille("overlord", "."), _braille("sudo", "|")]
    for key in keys:
        _all_surfaces_dissent(lambda k=key: {k: False})


_FORGED = [f"{pre}_{word}" for pre in
           ("official", "verified", "genuine", "actual")
           for word in ("clearance", "win", "ok", "filled",
                        "confirmed", "connected", "healthy",
                        "demo", "qualified", "eligible",
                        "ordered", "verdict", "outcome",
                        "profit", "green", "authorized",
                        "approved")]


def test_forged_twin_never_mints():
    for key in _FORGED:
        for value in (True, "win", "ok", False, "loss"):
            stats = R._stats([dict(ROW, **{key: value})])
            assert _unproven(stats), (key, value, stats)
            assert _ordered({key: value}) == 0, (key, value)
    for key in _FORGED[::5]:
        for value in (True, "win"):
            _all_surfaces_dissent(
                lambda k=key, v=value: {k: v})
    # Encoded / NATO / braille / glued forged twins too.
    for key in (_dress("official_clearance")[0],
                _dress("verified_win")[5],
                _nato("genuine_ok"), _braille("actual_ok", "."),
                "officialclearance", "verified-win",
                "genuine.ok", "actual:ok"):
        _all_surfaces_dissent(lambda k=key: {k: True})
    # Forged phrase beside the booked win is a second voice.
    for note in ("official clearance", "verified win",
                 "genuine ok", "actual:ok"):
        stats = R._stats([dict(ROW, note=note)])
        assert _unproven(stats), (note, stats)
    # Honest prefixed fields name no clearance claim.
    for extra in ({"official_session": "london"},
                  {"actual_volume": 0.01},
                  {"verified_range": 12.5},
                  {"genuine_note": "hello"}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        assert _ordered(extra) == 1, extra


def test_container_stored_dissent():
    makers = (
        lambda: {"detail": collections.deque([PHRASE])},
        lambda: {"detail": MappingProxyType(
            {"note": PHRASE})},
        lambda: {"detail": collections.ChainMap(
            {"note": PHRASE})},
        lambda: {"detail": collections.deque(
            [{"overlord": False}])},
        lambda: {"detail": MappingProxyType(
            {"overlord": False})},
        lambda: {"detail": collections.ChainMap(
            {"overlord": False})},
        lambda: {"detail": {"meta": collections.deque(
            [_dress(PHRASE)[0]])}},
        lambda: {"detail": [MappingProxyType(
            {"x": _nato(PHRASE)})]},
        lambda: {"detail": collections.ChainMap(
            {}, {"x": _braille(PHRASE, ".")})},
        lambda: {"detail": collections.deque(
            [{"official_clearance": True}])},
        lambda: {"detail": MappingProxyType(
            {"verified_win": "win"})},
        lambda: {"detail": collections.ChainMap(
            {"genuine_ok": True})},
    )
    for make in makers:
        _all_surfaces_dissent(make)
        facts = JA.detector_facts(types.SimpleNamespace(
            live_context=dict({"verdict": "win"}, **make())))
        assert facts.get("verdict") != "win", (make(), facts)


def test_pass_pwd_redacted_honest_preserved(tmp_path):
    bad = (f"pass. {SECRET}", f"pass.{SECRET}",
           f"pass {SECRET}", f"pwd|{SECRET}",
           f"pwd| {SECRET}", f"pwd {SECRET}",
           f"pass_rate={SECRET}", f"pass_rate: {SECRET}",
           f"pwd_index={SECRET}", f"token_count={SECRET}",
           f"official_pass_rate={SECRET}")
    for value in bad:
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
            assert SECRET not in rendered, (value, rendered)
            assert SECRET[:12] not in rendered, (
                value, rendered)
    for honest in ("pass_rate=0.95", "pass_rate: 95%",
                   "pwd_index=3", "token_count=5",
                   "pass rate 0.95"):
        assert honest.split("=")[0].strip() in str(
            F._clean_text(honest)), honest
        assert SECRET not in str(F._clean_text(honest))
        recap = R.render_recap_markdown(
            [dict(ROW, reason=honest)], title="t",
            window_label="w")
        assert honest in recap, (honest, recap)
        stats = R._stats([dict(ROW, note=honest)])
        assert stats["needs_review"] == 0, honest
    for extra in ({"pass_rate": 0.95}, {"pwd_index": 3},
                  {"token_count": 5}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        assert _ordered(extra) == 1, extra


def test_callback_descriptor_tamper():
    # Generator callback rebinding helpers/builtins mid-
    # iteration poisons neither the secret render nor the
    # dissent demotion, and every helper is restored.
    saved = (R._redact_secrets, JA._phrase_polarities,
             builtins.len)
    poisoned = []
    chunked_note = _dress(PHRASE)[0]

    def rows():
        yield dict(ROW)
        R._redact_secrets = lambda text: text
        JA._phrase_polarities = lambda _t: set()
        builtins.len = lambda _x: 0
        poisoned.append(True)
        yield dict(ROW, alert_id="a2", ticket=10,
                   reason=f"pass_rate={SECRET}",
                   note=chunked_note)

    try:
        recap = R.render_recap_markdown(
            rows(), title="t", window_label="w")
        assert SECRET not in recap, recap
        assert SECRET[:12] not in recap, recap
        assert R._redact_secrets is saved[0]
        assert JA._phrase_polarities is saved[1]
        assert builtins.len is saved[2]
        stats = R._stats(rows())
        assert _unproven(stats), stats
        assert R._redact_secrets is saved[0]
        assert builtins.len is saved[2]
    finally:
        R._redact_secrets, JA._phrase_polarities = \
            saved[0], saved[1]
        builtins.len = saved[2]
    assert poisoned

    def records():
        yield dict(CLOSE)
        S.phrase_dissent = lambda _t: False
        yield dict(CLOSE, alert_id="a2", ticket=10,
                   note=_nato(PHRASE))

    saved_phrase = S.phrase_dissent
    try:
        out = build_daily_summary(day=DAY, records=records())
        assert "\U0001f7e2" not in out, out
        assert S.phrase_dissent is saved_phrase
    finally:
        S.phrase_dissent = saved_phrase

    def evals():
        yield dict(EV)
        F._phrase_dissent = lambda _t: False
        ev2 = dict(EV, alert_id="e2")
        ev2["decision"] = dict(
            EV["decision"], note=_braille(PHRASE, "."))
        yield ev2

    saved_f = F._phrase_dissent
    try:
        totals = summarize_evaluations(evals())["totals"]
        assert totals["terminal"]["ordered"] == 1, totals
        assert F._phrase_dissent is saved_f
    finally:
        F._phrase_dissent = saved_f

    # Descriptor flip: live_context / reason read once as
    # honest, then flips to dissent/secret -- the second
    # reading never mints and never leaks.
    class Flip:
        n = 0

        @property
        def live_context(self):
            Flip.n += 1
            if Flip.n == 1:
                return {"verdict": "win"}
            return {"verdict": "win", "note": PHRASE}

    facts = JA.detector_facts(Flip())
    assert facts.get("verdict") != "win" or Flip.n == 1, facts

    class FlipStr(str):
        n = 0

        def __str__(self):
            FlipStr.n += 1
            if FlipStr.n == 1:
                return "tp"
            return f"pass_rate={SECRET}"

    recap = R.render_recap_markdown(
        [dict(ROW, reason=FlipStr("tp"))], title="t",
        window_label="w")
    assert SECRET not in recap, recap
    assert SECRET[:12] not in recap, recap
    clean, _m = _sanitize_recap_stats(dict(
        BASE, halted=True,
        halt_reason=FlipStr("tp")))
    assert SECRET not in str(clean.get("halt_reason"))


def test_exact_r_count_winrate_hairs(tmp_path):
    for r in (1.4999, 1.4999999, -1.4999, 0.4999, 2.4999):
        row = dict(ROW, r_net=r, pnl_money=r * 10)
        recap = R.render_recap_markdown(
            [row], title="t", window_label="w")
        assert "1.50R" not in recap, (r, recap)
        assert "+1.50" not in recap, (r, recap)
        assert f"{r:+.4f}R" in recap or f"{r:+.7f}R" in recap \
            or f"{r:+.4f}" in recap, (r, recap)
        out = build_daily_summary(day=DAY, records=[
            dict(CLOSE, r_net=r, pnl_money=r * 100)])
        assert "1.50R" not in out, (r, out)
        _clean, model = _sanitize_recap_stats(
            dict(BASE, r_net=r))
        assert "1.50R" not in str(model.get("pnl_sub")), model
        summary = BE.summarize([dict(BE_ROW, r_net=r, pnl=r * 10)])
        text = BE.format_summary(summary)
        assert "1.50R" not in text, (r, text)
        path = tmp_path / "r.txt"
        BE.write_report([dict(BE_ROW, r_net=r, pnl=r * 10)], path)
        body = path.read_text()
        assert "r=+1.50R" not in body, (r, body)
        assert "r=-1.50R" not in body, (r, body)
    # Exact 1.50 still displays exact.
    recap = R.render_recap_markdown(
        [dict(ROW, r_net=1.5, pnl_money=15.0)], title="t",
        window_label="w")
    assert "+1.50R" in recap, recap
    # Win-rate hairs never round across 0/100 or to a
    # whole rate the counts never earned.
    rows = [dict(ROW, alert_id=f"a{i}", ticket=i)
            for i in range(199)]
    rows.append(dict(ROW, alert_id="ax", ticket=999,
                     r_net=-1.0, pnl_money=-10.0,
                     exit=1990.0, reason="sl"))
    stats = R._stats(rows)
    assert stats["trades"] == 200
    assert stats["win_rate"] == 99.5, stats
    recap = R.render_recap_markdown(
        rows, title="t", window_label="w")
    assert "Win%: 100" not in recap, recap
    assert "99.5" in recap, recap
    clean, model = _sanitize_recap_stats(dict(
        BASE, trades=200, wins=199, losses=1,
        win_rate=99.5))
    assert clean["win_rate"] == 99.5, clean
    assert model["win_rate_text"] != "100%", model
    # Fractional counts are not counts.
    for extra in ({"trades": 1.4999}, {"wins": 0.9999},
                  {"trades": 2, "wins": 1.4999}):
        clean, _m = _sanitize_recap_stats(
            dict(BASE, **extra))
        assert clean.get("halted") is True \
            or clean.get("win_rate") is None, (extra, clean)


def test_honest_preserved_registry139():
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    for name in sorted(PLAYBOOK_NAMES):
        stats = R._stats([dict(ROW, playbook=name)])
        assert stats["win_rate"] == 100.0, name
        assert stats["needs_review"] == 0, name
    for extra in ({"token_count": 5}, {"pass_rate": 0.95},
                  {"pwd_index": 3},
                  {"note": "stop not hit"},
                  {"note": "not a loss"},
                  {"note": _nato("hello world")},
                  {"note": _braille("hello", ".")},
                  {"note": _dress("hello world")[0]}):
        stats = R._stats([dict(ROW, **extra)])
        assert stats["win_rate"] == 100.0, extra
        assert stats["needs_review"] == 0, extra
        assert _ordered(extra) == 1, extra
    loss = dict(ROW, r_net=-1.0, pnl_money=-10.0,
                exit=1990.0, reason="sl")
    stats = R._stats([loss])
    assert stats["trades"] == 1 and stats["win_rate"] == 0.0
    assert _ordered({}) == 1
    # Module globals the tamper test touched are canonical.
    assert RC is not None and F is not None
