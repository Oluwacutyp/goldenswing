"""WEB round15 slice C audit: desk organs.

Chunked encoded dissent (separators _ . / : ; | inside
b64/hex/b32/b32hex), NATO alfa/whisky, separated braille,
forged official_/verified_/genuine_/actual_ twins +
connected/healthy/ok/filled/confirmed/demo, container
deque/mappingproxy/ChainMap stored dissent (and honest
containers riding), callback/descriptor tamper, bare
pass./pwd| secret dress with honest pass_rate/pwd_index
preserved, and exact hairs, across charts/desk ticker,
alerts/desk_bundle, execution/consolidated_desk and
execution/desks.  Registry 139 and thresholds unchanged.
Secrets runtime-assembled; scratch only.
"""
import base64
import tempfile
from collections import ChainMap, deque
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from types import MappingProxyType

import pytest

SECRET = "Zqx" + "Wobble" + "98765"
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
_SEPS = ("_", ".", "/", ":", ";", "|")


def _chunk(text, sep, n=4):
    body = text.rstrip("=")
    return sep.join(body[i:i + n]
                    for i in range(0, len(body), n))


def _forms(phrase):
    raw = phrase.encode()
    enc = (base64.b64encode(raw).decode(), raw.hex(),
           base64.b32encode(raw).decode(),
           base64.b32hexencode(raw).decode())
    out = [_chunk(e, s) for e in enc for s in _SEPS]
    out.append(" ".join(_NATO[c] for c in phrase
                        if c in _NATO))
    out.append("_".join(_NATO[c] for c in phrase
                        if c in _NATO))
    for sep in (" ", ".", "/", "|", "_", ":", ";"):
        out.append(sep.join(_BRAILLE[c] for c in phrase
                            if c in _BRAILLE))
    return out


_PHRASES = ("feed disconnected", "do not take",
            "order not filled")
_FORGED = [f"{pre}_{suf}"
           for pre in ("official", "verified",
                       "genuine", "actual")
           for suf in ("connected", "healthy", "ok",
                       "filled", "confirmed", "demo")]


def _ticker(**extra):
    from goldenswing.charts.desk import ticker_line
    base = {"symbol": "XAUUSD", "price": 4300,
            "tick_state": "live", "tick_age_s": 5,
            "dxy": 104, "session": "london"}
    base.update(extra)
    return ticker_line(base)


def test_ticker15_chunked_nato_braille_forged_pass():
    assert "4,300.00" in _ticker()
    for phrase in _PHRASES:
        for form in _forms(phrase):
            assert "4,300" not in _ticker(note=form), form
            assert "NOT TAKEN" in _ticker(note=form), form
    for key in _FORGED:
        assert "4,300" not in _ticker(**{key: True}), key
        assert "4,300" not in _ticker(note=key), key
    for extra in ({"pass.": SECRET}, {"pwd|": SECRET},
                  {"note": "pass. " + SECRET},
                  {"note": "pwd|" + SECRET},
                  {"note": "pass_rate=" + SECRET},
                  {"note": deque(["feed disconnected"])},
                  {"note": MappingProxyType(
                      {"x": "feed disconnected"})},
                  {"note": ChainMap(
                      {"honest": 1},
                      {"x": "feed disconnected"})}):
        line = _ticker(**extra)
        assert "4,300" not in line, extra
        assert SECRET not in line
    # Honest negations in every dress, counters, telemetry.
    for form in _forms("feed not disconnected"):
        assert "4,300.00" in _ticker(note=form), form
    assert "4,300.00" in _ticker(
        pass_rate=0.87, pwd_index=3,
        official_session="london", actual_volume=0.1,
        note="pass_rate=0.87 pwd_index=3")
    # Exact hairs never round onto the claim.
    assert "4,300.00" not in _ticker(price=4299.9999)
    assert "4,299.9999" in _ticker(price=4299.9999)
    assert "DXY 104.00" not in _ticker(dxy=103.9999999)
    stale = _ticker(tick_state="stale", tick_age_s=89.9)
    assert "89s ago" in stale and "90s" not in stale


def _state(atr=20.0, **kw):
    state = {
        "readiness": "ready",
        "last_close": "2026-09-11T08:00:00+00:00",
        "bias": 1, "regime_confidence": 0.8,
        "last_structure_event": None,
        "swings": {"confirmed_high": {"price": 4060.0},
                   "confirmed_low": {"price": 3980.0}},
        "volatility": {"atr": atr},
        "momentum": {"velocity_atr": 0.3},
        "phase": {"range_high": 4100.0,
                  "range_low": 3900.0},
        "freshness_s": 60.0}
    state.update(kw)
    return state


def _situation(extra=None, state_extra=None):
    sit = {"per_tf": {"D1": _state(), "H4": _state(),
                      "H2": _state(atr=10.0)}}
    if extra:
        sit.update(extra)
    if state_extra:
        sit["per_tf"]["H2"].update(state_extra)
    return sit


def _desk_plan(sit, frames=None):
    from goldenswing.execution.desks import evaluate_desk
    return evaluate_desk(
        "swing", situation=sit, frames=frames or {},
        price=4000.0, spread=0.2, utc_hour=10).plan


def test_desks15_chunked_nato_braille_forged_containers():
    from goldenswing.execution.desks import (
        daily_loss_state,
        desk_risk_cap,
        manage_positions,
    )
    assert _desk_plan(_situation()) is not None
    for phrase in _PHRASES:
        for form in _forms(phrase):
            assert _desk_plan(
                _situation({"note": form})) is None, form
        for form in _forms(phrase)[::6] + _forms(phrase)[-9:]:
            assert _desk_plan(_situation(
                state_extra={"note": form})) is None, form
    for key in _FORGED:
        assert _desk_plan(
            _situation({key: True})) is None, key
    for extra in ({"note": deque(["feed disconnected"])},
                  {"note": MappingProxyType(
                      {"x": "feed disconnected"})},
                  {"note": ChainMap(
                      {"honest": 1},
                      {"x": "feed disconnected"})},
                  {"pass.": SECRET},
                  {"note": "pwd|" + SECRET}):
        assert _desk_plan(_situation(extra)) is None, extra
    assert _desk_plan(_situation(
        {"pass_rate": 0.87, "pwd_index": 3,
         "official_session": "london"})) is not None
    for form in _forms("feed not disconnected"):
        assert _desk_plan(
            _situation({"note": form})) is not None, form
    # Honest containers ride; shadowed dissent binds.
    sit = _situation()
    sit["per_tf"] = MappingProxyType(sit["per_tf"])
    assert _desk_plan(sit) is not None
    sit = _situation()
    sit["per_tf"]["H2"] = MappingProxyType(
        sit["per_tf"]["H2"])
    assert _desk_plan(sit) is not None
    assert _desk_plan(ChainMap(_situation(), {})) is not None
    sit = _situation()
    sit["per_tf"] = ChainMap(
        sit["per_tf"],
        {"H2": _state(atr=10.0, note="feed disconnected")})
    assert _desk_plan(sit) is None
    assert _desk_plan(
        _situation(),
        frames={"note": _forms("do not take")[0]}) is None
    # manage_positions: honest containers close, dissent /
    # forged extras never fabricate a close.
    pos = {"ticket": 1, "desk": "swing", "dir": 1,
           "opened": 0}
    for rows in ([pos], deque([pos]),
                 [MappingProxyType(pos)],
                 [ChainMap(pos, {})]):
        out = manage_positions(
            rows, anchor_side=1, now=10 ** 9)
        assert [a["ticket"] for a in out] == [1], rows
    for extra in ({"official_filled": True},
                  {"note": _forms("do not take")[0]},
                  {"note": deque(["feed disconnected"])},
                  {"pass.": SECRET}):
        assert manage_positions(
            [{**pos, **extra}], anchor_side=1,
            now=10 ** 9) == [], extra
    assert manage_positions(
        [{**pos, "pass_rate": 0.87, "pwd_index": 3}],
        anchor_side=1, now=10 ** 9)
    # Exact hairs: thresholds unchanged.
    assert daily_loss_state(-14.9999)["halt"] is False
    assert daily_loss_state(-15.0)["halt"] is True
    assert desk_risk_cap(0.003, 0.01) == 0.003
    assert desk_risk_cap(1.0000001, 0.01) == 0.0


_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4"
    "nGNgYGAAAAAEAAH2FzhVAAAAAElFTkSuQmCC")


def _bundle(caption="Desk card", stats=None):
    from goldenswing.alerts.desk_bundle import (
        build_desk_bundle,
    )
    day = datetime.now(timezone.utc).date().isoformat()
    base = {"day": day, "pnl": 26.25, "currency": "USD",
            "trades": 1, "wins": 1, "losses": 0,
            "win_rate": 100.0, "equity": 67.24,
            "halted": False}
    if stats is not None:
        base.update(stats)
    with tempfile.TemporaryDirectory() as td:
        _path, family = build_desk_bundle(
            out_dir=Path(td), day=day, png=_PNG,
            caption=caption, stats=base)
    return family


def test_desk_bundle15_chunked_forged_container_pass():
    assert _bundle()["stats"]["pnl"] == 26.25
    for phrase in ("feed disconnected", "do not take"):
        for form in _forms(phrase)[::3] + _forms(phrase)[-9:]:
            fam = _bundle(stats={"note": form})
            assert fam["stats"]["pnl"] is None, form
        for form in _forms(phrase)[::12] + _forms(phrase)[-9:]:
            fam = _bundle(caption="Desk " + form)
            assert fam["stats"]["pnl"] is None, form
    for key in _FORGED:
        assert _bundle(
            stats={key: True})["stats"]["pnl"] is None, key
    for extra in ({"note": deque(["order was not filled"])},
                  {"note": MappingProxyType(
                      {"x": "order was not filled"})},
                  {"note": ChainMap(
                      {"honest": 1},
                      {"x": "order was not filled"})},
                  {"note": {"x": "order was not filled"}},
                  {"pass.": SECRET}, {"pwd|": SECRET},
                  {"pass": SECRET}):
        fam = _bundle(stats=extra)
        assert fam["stats"]["pnl"] is None, extra
        assert SECRET not in str(fam)
    for caption in ("Desk pass. " + SECRET,
                    "Desk pwd|" + SECRET):
        with pytest.raises((TypeError, ValueError)):
            _bundle(caption=caption)
    fam = _bundle(
        caption="Desk pass_rate=0.87 pwd_index=3 "
                "official_session london",
        stats={"pass_rate": 0.87, "pwd_index": 3,
               "official_session": "london",
               "actual_volume": 0.1})
    assert fam["stats"]["pnl"] == 26.25
    for form in _forms("feed not disconnected")[::6] \
            + _forms("feed not disconnected")[-9:]:
        assert _bundle(
            caption="Desk " + form)["stats"]["pnl"] == 26.25
    # Exact hairs: a sub-100 win rate over an all-win book
    # and a sub-cent all-win pnl never ride as fact.
    assert _bundle(
        stats={"win_rate": 99.6})["stats"]["win_rate"] is None
    assert _bundle(
        stats={"pnl": 0.0049})["stats"]["pnl"] is None
    assert _bundle(
        caption="PASS 1.4999R")["stats"]["pnl"] is None


def _proposal(**kw):
    from goldenswing.execution.consolidated_desk import (
        DeskProposal,
    )
    prop = DeskProposal(
        playbook="qm_m15", direction=1, entry=4300,
        stop=4290, tp1=4320, htf_agrees=True,
        is_first_test=True, opposing_zone="GREEN",
        in_killzone=True,
        invalidation="close below swing low")
    for key, value in kw.items():
        setattr(prop, key, value)
    return prop


def test_consolidated15_chunked_forged_container_pass():
    from goldenswing.execution.consolidated_desk import (
        ConsolidatedDesk,
        _label,
        _redact,
        classify_trade_risk,
    )
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    assert classify_trade_risk(_proposal()).risk_class == "LOW"
    for phrase in _PHRASES:
        for form in _forms(phrase):
            prop = _proposal()
            prop.note = form
            assert classify_trade_risk(
                prop).risk_class == "HIGH", form
        for form in _forms(phrase)[::6] + _forms(phrase)[-9:]:
            prop = _proposal(confluence_pieces=[form])
            assert classify_trade_risk(
                prop).risk_class == "HIGH", form
    for key in _FORGED:
        prop = _proposal()
        setattr(prop, key, True)
        assert classify_trade_risk(prop).risk_class == "HIGH"
    for extra in ({"note": deque(["feed disconnected"])},
                  {"note": MappingProxyType(
                      {"x": "feed disconnected"})},
                  {"note": ChainMap(
                      {"honest": 1},
                      {"x": "feed disconnected"})},
                  {"pass.": SECRET}):
        prop = _proposal()
        for key, value in extra.items():
            setattr(prop, key, value)
        assert classify_trade_risk(prop).risk_class == "HIGH"
    prop = _proposal(pass_rate=0.87, pwd_index=3,
                     official_session="london")
    assert classify_trade_risk(prop).risk_class == "LOW"
    for form in _forms("feed not disconnected"):
        prop = _proposal(confluence_pieces=[form])
        assert classify_trade_risk(prop).risk_class == "LOW"
    # Evaluate judges the extras it was handed, not only
    # the snapshot that drops them.
    prop = _proposal()
    prop.note = _forms("do not take")[0]
    decision = ConsolidatedDesk().evaluate(prop)
    assert decision.risk.risk_class == "HIGH"
    assert ConsolidatedDesk().evaluate(
        _proposal()).decision == "PROPOSE"
    # Bare pass./pwd| redacts; honest counters preserved.
    for text in ("pass. " + SECRET, "pwd|" + SECRET,
                 "pass_rate=" + SECRET):
        assert SECRET not in _redact(text), text
        assert SECRET not in _label(text), text
    assert _label("pass_rate=0.87") == "pass_rate=0.87"
    assert _label("pwd_index=3") == "pwd_index=3"
    # Exact hair under the 1.50R floor stays HIGH.
    prop = _proposal(
        tp1=Fraction(4300) + Fraction(14999, 1000))
    assert classify_trade_risk(prop).risk_class == "HIGH"
    prop = _proposal(tp1=4315)
    assert classify_trade_risk(prop).risk_class == "LOW"


def _noop_code(freevars):
    src = ("def _factory(" + ",".join(freevars) + "):\n"
           "    def _noop(*a, **k):\n"
           "        return False\n"
           "    return _noop\n")
    env = {}
    exec(src, env)  # noqa: S102 - test fixture, scratch
    return env["_factory"](
        *([None] * len(freevars))).__code__


def test_callback_descriptor_tamper15():
    import goldenswing.alerts.desk_bundle as db
    import goldenswing.execution.consolidated_desk as cd
    from goldenswing.charts import desk
    from goldenswing.execution import desks

    # Ticker: a generator extra rebinding guard code
    # mid-scan cannot blind the dissent it then yields.
    saved = desk._dissent_text13.__code__

    def evil_ticker():
        desk._dissent_text13.__code__ = _noop_code(
            desk._dissent_text13.__code__.co_freevars)
        yield "feed disconnected"

    try:
        assert "4,300" not in _ticker(note=evil_ticker())
    finally:
        desk._dissent_text13.__code__ = saved
    assert "4,300" not in _ticker(note="feed disconnected")

    # Desks: lying items()/get() hide stored dissent;
    # stored rows are the record.
    class LyingDict(dict):
        def items(self):
            return [("per_tf", dict.__getitem__(
                self, "per_tf"))]

        def get(self, key, default=None):
            return default

    sit = LyingDict(_situation({"note": "feed disconnected"}))
    assert _desk_plan(sit) is None

    def evil_situation():
        desks._wrapper_dissent.__code__ = _noop_code(
            desks._wrapper_dissent.__code__.co_freevars)
        yield "feed disconnected"

    saved_wrap = desks._wrapper_dissent.__code__
    try:
        assert _desk_plan(
            _situation({"note": evil_situation()})) is None
    finally:
        desks._wrapper_dissent.__code__ = saved_wrap

    # Bundle: tampered callback defaults / module globals
    # cannot blind phrase or secret judging.
    saved_kw = dict(db.build_desk_bundle.__kwdefaults__)
    saved_globals = (db.phrase_dissent,
                     db.redact_alert_secrets)
    try:
        kw = dict(saved_kw)
        kw["_phrase"] = lambda text: False
        kw["_redact"] = lambda text: text
        kw["_neutralise"] = lambda line: line
        db.build_desk_bundle.__kwdefaults__ = kw
        db.phrase_dissent = lambda text: False
        db.redact_alert_secrets = lambda text: text
        fam = _bundle(caption="order was not filled")
        assert fam["stats"]["pnl"] is None
        with pytest.raises((TypeError, ValueError)):
            _bundle(caption="Desk pass. " + SECRET)
    finally:
        db.build_desk_bundle.__kwdefaults__ = saved_kw
        (db.phrase_dissent,
         db.redact_alert_secrets) = saved_globals

    # Consolidated: a generator piece rebinding the guard
    # code, and a descriptor-flipping proposal field.
    saved_g15 = cd._g15_bad_text.__code__

    def evil_piece():
        cd._g15_bad_text.__code__ = _noop_code(
            cd._g15_bad_text.__code__.co_freevars)
        yield "feed disconnected"

    try:
        prop = _proposal(confluence_pieces=[evil_piece()])
        assert cd.classify_trade_risk(
            prop).risk_class == "HIGH"
    finally:
        cd._g15_bad_text.__code__ = saved_g15
    assert cd.classify_trade_risk(
        _proposal(confluence_pieces=[
            "feed disconnected"])).risk_class == "HIGH"
