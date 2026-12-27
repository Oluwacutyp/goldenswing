"""WEB round16 slice C: tv/reader/study/live-pages/adapter.

Round16 shapes beside the exact claim, past web15/charts15/
feed15 (chunked b64/hex/b32, NATO, braille, official_ twins,
bare pass./pwd|): seam-chunked and double-encoded
base85/ascii85/uu dissent, morse slash/pipe/unicode and
punycode/caesar/atbash/reversed dissent, authority synonyms
(authenticated/real/true/valid/recognized/recognised) and
transformed authority (rot13/reversed/atbash/caesar/encoded/
morse/punycode) beside identity/outcome stems, dressed
secrets (chunked/uu/double assignment, parenthetical
encoding labels, authenticated_pass), poisoned caches and
callback pin/restore.  Honest pass_rate/pwd_index,
official/real_volume, true_range, valid_range,
authenticated_session, confirmed_high, xn--mnchen-3ya and
session/token_count stand; negations in every dress stand.
Registry 139.  Secrets are runtime-assembled only.
"""
from __future__ import annotations

import base64
import binascii
import codecs
import html
import json
import re
import tempfile
import time
from pathlib import Path

import pytest

SECRET = "Zqx" + "Wobble" + "98765"
SEPS = "_./:;|"
_MORSE = {c: code for c, code in zip(
    "abcdefghijklmnopqrstuvwxyz",
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --..".split())}


def _chunk(text, sep, width=4):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _caesar(word, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if "a" <= c <= "z" else c for c in word)


def _atbash(word):
    return word.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


def _morse(word, sep=" "):
    return sep.join(_MORSE[c] for c in word if c in _MORSE)


def _births(raw):
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "uu": binascii.b2a_uu(raw).decode().strip(),
    }


def _forms(phrase):
    """Round16 dress of one dissent phrase."""
    out = {}
    for name, enc in _births(phrase.encode()).items():
        out[name] = enc
        for sep in SEPS:
            out[name + sep] = _chunk(enc, sep)
        double = base64.b85encode(enc.encode()).decode()
        out[name + "-dbl"] = double
        out[name + "-dblchunk"] = _chunk(double, "_")
        out[name + "-dblb64"] = base64.b64encode(
            enc.encode()).decode()
    squashed = phrase.replace(" ", "")
    for sep in (" ", "/", "|"):
        out[f"morse{sep!r}"] = _morse(squashed, sep)
    out["morse-uni"] = _morse(squashed).replace(
        "-", "—").replace(".", "·")
    out["morse-phrase"] = " / ".join(
        _morse(w) for w in phrase.split())
    out["puny"] = f"xn--{squashed}-"
    for shift in (1, 3, 7, 25):
        out[f"caesar{shift}"] = _caesar(phrase, shift)
    out["atbash"] = _atbash(phrase)
    out["rot13"] = codecs.encode(phrase, "rot_13")
    out["reversed"] = phrase[::-1]
    return out


_AUTH16 = ("authenticated", "real", "true", "valid",
           "recognized", "recognised")


def _auth_forms():
    """Forged authority beside identity/outcome stems,
    dissenting value (agreeing twins sampled separately)."""
    out = {}
    for auth in _AUTH16:
        for stem, value in (
                ("filled", "false"), ("connected", "false"),
                ("healthy", "false"), ("ok", "false"),
                ("confirmed", "false"), ("demo", "live"),
                ("owner", "mirror"), ("chat", "mirror")):
            out[f"{auth}_{stem}"] = f"{auth}_{stem}={value}"
    for auth in ("official", "authenticated", "verified",
                 "real", "true", "valid", "recognized"):
        dressed = {
            "rot13": codecs.encode(auth, "rot_13"),
            "rev": auth[::-1],
            "atbash": _atbash(auth),
            "caesar3": _caesar(auth, 3),
            "caesar7": _caesar(auth, 7),
            "b85": base64.b85encode(auth.encode()).decode(),
            "a85": base64.a85encode(auth.encode()).decode(),
            "uu": binascii.b2a_uu(auth.encode()).decode().strip(),
            "morse": _morse(auth),
            "puny": f"xn--{auth}-",
        }
        for name, form in dressed.items():
            out[f"{auth}-{name}"] = f"{form}_filled=false"
        for name, form in {
                "rot13": codecs.encode("filled", "rot_13"),
                "rev": "filled"[::-1],
                "atbash": _atbash("filled"),
                "caesar3": _caesar("filled", 3)}.items():
            out[f"{auth}-stem-{name}"] = f"{auth}_{form}=false"
    return out


def _secret_forms():
    out = {}
    for name, enc in _births(
            ("password=" + SECRET).encode()).items():
        out[name] = enc
        for sep in SEPS:
            out[name + sep] = _chunk(enc, sep)
        double = base64.b85encode(enc.encode()).decode()
        out[name + "-dbl"] = double
        out[name + "-dblchunk"] = _chunk(double, "_")
    for label in ("base85", "ascii85", "uu", "morse",
                  "punycode", "caesar", "rot13"):
        out[f"paren-{label}"] = f"pass ({label}) {SECRET}"
        out[f"paren-pwd-{label}"] = f"pwd ({label}): {SECRET}"
    out["auth-pass"] = f"authenticated_pass={SECRET}"
    out["auth-password"] = f"valid_password={SECRET}"
    return out


_HONEST = (
    "pass_rate=0.87", "pwd_index=3", "official_volume=1234",
    "real_volume=1234", "true_range=1.25", "valid_range=1.2",
    "authenticated_session=open", "official_session=london",
    "xn--mnchen-3ya", "confirmed_high=4060",
    "feed not disconnected", "session range held",
    _chunk(base64.b85encode(b"gold long entry").decode(), "_"),
)


# ---------------- tv_page ----------------

def _tv_cfg(note="session range held", **extra):
    now = int(time.time())
    cfg = {
        "bars": [{"time": now - 3600 + i * 60, "open": 3700.0,
                  "high": 3702.0, "low": 3698.0,
                  "close": 3701.0} for i in range(20)],
        "lines": [{"price": 3701.0, "title": "Entry 3701"},
                  {"price": 3690.0, "title": "Stop 3690"}],
        "header": {"role": "A", "arrow": "▲ LONG", "fresh": ""},
        "ledger": [note]}
    cfg.update(extra)
    return cfg


def test_tv16_births_morse_puny_caesar_drop_plan():
    from goldenswing.charts import tv_page as tv
    assert tv._clean_cfg(_tv_cfg())["lines"]
    leaked = []
    for phrase in ("order was not filled",
                   "feed disconnected", "do not take"):
        for name, form in _forms(phrase).items():
            out = tv._clean_cfg(_tv_cfg(form))
            if out["lines"] or out["header"]["arrow"]:
                leaked.append((phrase, name))
    assert leaked == []
    for name, form in _forms("feed not disconnected").items():
        assert tv._clean_cfg(_tv_cfg(form))["lines"], name
    for honest in _HONEST:
        assert tv._clean_cfg(_tv_cfg(honest))["lines"], honest


def test_tv16_authority_synonym_transformed_twins():
    from goldenswing.charts import tv_page as tv
    leaked = []
    for name, form in _auth_forms().items():
        out = tv._clean_cfg(_tv_cfg(form))
        if out["lines"] or out["header"]["arrow"]:
            leaked.append(("note", name))
        key, _, value = form.rpartition("=")
        out = tv._clean_cfg(_tv_cfg(extra={
            "filled": True, key: False if value == "false"
            else value}))
        if out["lines"]:
            leaked.append(("extra", name))
    assert leaked == []
    # Agreeing forged mints nothing: plan stands, the twin
    # never rides the ledger (charts15 semantics, new dress).
    for form in ("authenticated_filled=true",
                 "real_connected=true",
                 codecs.encode("official", "rot_13")
                 + "_filled=true"):
        out = tv._clean_cfg(_tv_cfg(form))
        assert out["lines"], form
        assert form.split("=")[0] not in " ".join(
            out["ledger"]), form
    # Fresh line / symbol: synonym + transformed twins.
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    honest = tv._fresh_line("M1", {"M1": {
        "last_bar": now, "quality": "healthy"}})
    assert "healthy" in honest
    for row in ({"last_bar": now, "quality": "healthy",
                 "authenticated_healthy": "stale"},
                {"last_bar": now, "quality": "healthy",
                 "note": _forms("feed disconnected")["uu_"]},
                {"last_bar": now,
                 "valid_healthy": "healthy"}):
        assert "healthy" not in tv._fresh_line(
            "M1", {"M1": row}), row
    assert tv._symbol("authenticated_filled") == "unknown"
    assert tv._symbol(_morse("take")) == "unknown"
    assert tv._symbol("XAUUSD") != "unknown"


def test_tv16_dressed_secrets_never_ride():
    from goldenswing.charts import tv_page as tv
    leaked = []
    for name, form in _secret_forms().items():
        out = tv._clean_cfg(_tv_cfg(form))
        tail = form.split()[-1]
        if SECRET in json.dumps(out) \
                or SECRET in tv._text_cap(form) \
                or SECRET in tv._html_escape(form) \
                or (len(tail) >= 14
                    and tail[:14] in tv._text_cap(form)):
            leaked.append(name)
    assert leaked == []
    assert tv._text_cap("pass_rate=0.87") == "pass_rate=0.87"
    assert tv._text_cap("pwd_index=3") == "pwd_index=3"
    assert tv._text_cap("real_volume=1234") == "real_volume=1234"


def test_tv16_poisoned_lib_cache_and_callback_restore():
    from goldenswing.charts import tv_page as tv
    # Poisoned library cache is not the pinned bundle.
    saved_cache = tv._LIB_CACHE
    tv._LIB_CACHE = "forged bundle authenticated_filled"
    try:
        assert "forged bundle" not in tv.lwc_js()
    finally:
        tv._LIB_CACHE = saved_cache
    # A generator extra rebinding the round16 judge / vocab
    # mid-scan cannot blind the dissent it then yields.
    form = _forms("feed disconnected")["b85_"]

    def evil():
        tv._dissent16_text = lambda value: False
        tv._AUTH16 = ()
        yield form

    out = tv._clean_cfg(_tv_cfg(extra=evil()))
    assert out["lines"] == []
    assert tv._clean_cfg(_tv_cfg(form))["lines"] == []
    assert tv._clean_cfg(_tv_cfg())["lines"]


# ---------------- reader_page ----------------

def _reader_avail(txt=None, **kw):
    from goldenswing.charts.reader_page import _clean_reader
    reader = {
        "available": True,
        "verdict_line": "All agree long " + (txt or ""),
        "confluence_line": "", "entry_line": "",
        "validity_line": "valid now", "as_of": "", "rows": []}
    reader.update(kw)
    clean = _clean_reader(reader)
    return bool(clean and clean.get("available"))


def test_reader16_births_authority_secret_withdraw():
    leaked = []
    for phrase in ("feed disconnected", "do not use",
                   "order was not filled"):
        for name, form in _forms(phrase).items():
            if _reader_avail(form):
                leaked.append((phrase, name))
    for name, form in _auth_forms().items():
        if _reader_avail(form):
            leaked.append(("auth-note", name))
        key, _, value = form.rpartition("=")
        if _reader_avail(**{
                key: False if value == "false" else value}):
            leaked.append(("auth-extra", name))
    for name, form in _secret_forms().items():
        if _reader_avail(form):
            leaked.append(("secret-note", name))
    assert leaked == []
    for name, form in _forms("feed not disconnected").items():
        assert _reader_avail(form), name
    for honest in _HONEST:
        assert _reader_avail(honest), honest
    assert _reader_avail(pass_rate=0.87, pwd_index=3,
                         real_volume=1234, true_range=1.25,
                         session_open=4299.5, token_count=5)


def test_reader16_secret_page_and_callback_restore():
    from goldenswing.charts import reader_page as rp
    from goldenswing.charts.reader_page import (
        build_reader_chart_page,
    )
    now = int(time.time()) // 900 * 900
    bars = [{"time": now - 900 * (10 - i), "open": 4300,
             "high": 4305, "low": 4295, "close": 4302,
             "volume": 10} for i in range(10)]
    for name, form in list(_secret_forms().items())[::7]:
        model = {"symbol": "XAUUSD", "tf": "M15",
                 "title": form, "note": form, "bars": bars,
                 "reader": None, "fib": [], "trendlines": [],
                 "levels": [], "rsi": [], "markers": []}
        with tempfile.TemporaryDirectory() as td:
            out = build_reader_chart_page(
                model, path=Path(td) / "p.html")
            page = out.read_text() if out else ""
        assert SECRET not in page, name
        tail = form.split()[-1]
        assert len(tail) < 14 or tail[:14] not in page, name
    # Callback rebinding the round16 judge/vocab mid-scan.
    form = _forms("feed disconnected")["uu_"]

    def evil():
        rp._auth16_text = lambda value: False
        rp._AUTH16 = ()
        yield form

    assert not _reader_avail(extra=evil())
    assert not _reader_avail(form)
    assert _reader_avail("session range held")


# ---------------- study_page ----------------

def _signal_page(ledger=None, title="t", header=None, **kw):
    from goldenswing.charts.study_page import build_chart_page
    now = int(time.time()) // 900 * 900
    bars = [{"time": now - 900 * (10 - i), "open": 4300,
             "high": 4305, "low": 4295, "close": 4302,
             "volume": 10} for i in range(10)]
    hdr = {"instrument": "XAUUSD", "title": title,
           "timestamp": "", "direction": 1, "entry": 4300,
           "stop": 4290, "targets": [4320], "is_golden": True}
    hdr.update(header or {})
    cfg = {"style": "signal", "header": hdr, "bars": bars,
           "ledger": ledger or []}
    cfg.update(kw)
    return build_chart_page(cfg)


def _entry_in(page):
    return '"entry":4300' in page.replace(" ", "")


def test_study16_births_authority_withdraw_entry():
    assert _entry_in(_signal_page())
    leaked = []
    for phrase in ("feed disconnected", "do not use"):
        for name, form in _forms(phrase).items():
            if _entry_in(_signal_page(ledger=[form])):
                leaked.append((phrase, name))
    for index, (name, form) in enumerate(
            _auth_forms().items()):
        if _entry_in(_signal_page(ledger=[form])):
            leaked.append(("auth-ledger", name))
        if index % 3:
            continue
        key, _, value = form.rpartition("=")
        value = False if value == "false" else value
        if _entry_in(_signal_page(**{key: value})):
            leaked.append(("auth-extra", name))
        if _entry_in(_signal_page(header={key: value})):
            leaked.append(("auth-header", name))
    assert leaked == []
    for name, form in list(
            _forms("feed not disconnected").items())[::3]:
        assert _entry_in(_signal_page(ledger=[form])), name
    for honest in _HONEST:
        assert _entry_in(_signal_page(ledger=[honest])), honest


def test_study16_dressed_secrets_and_bento():
    from goldenswing.charts.study_page import build_bento_model
    leaked = []
    for name, form in _secret_forms().items():
        page = _signal_page(ledger=[form], title=form)
        tail = form.split()[-1]
        if SECRET in page or (len(tail) >= 14
                              and tail[:14] in page):
            leaked.append(("page", name))
        if _entry_in(page):
            leaked.append(("entry", name))
        model = build_bento_model(
            {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
            kind="desk", ticker_text=form)
        ticker = model.get("ticker_text")
        if ticker and (SECRET in str(ticker) or (
                len(tail) >= 14 and tail[:14] in str(ticker))):
            leaked.append(("bento", name))
    assert leaked == []
    model = build_bento_model(
        {"trades": 1, "wins": 1, "losses": 0, "pnl": 10},
        kind="desk", ticker_text="pass_rate=0.87 real_volume=9")
    assert model.get("ticker_text")


def test_study16_callback_restore():
    from goldenswing.charts import study_page as sp
    form = _forms("feed disconnected")["a85|"]

    def evil():
        sp._auth16_text = lambda value: False
        sp._AUTH16 = ()
        yield form

    assert not _entry_in(_signal_page(ledger=evil()))
    assert not _entry_in(_signal_page(ledger=[form]))
    assert _entry_in(_signal_page())


# ---------------- webterminal_adapter ----------------

class _Rec:
    pass


def _tick(**extra):
    rec = _Rec()
    fields = {"symbol": "XAUUSD", "bid": 4300.0,
              "ask": 4300.2, "timestamp": int(time.time()),
              "spread": 20}
    fields.update(extra)
    for key, value in fields.items():
        setattr(rec, key, value)
    return rec


def _candle(**extra):
    fields = {"time": int(time.time()) - 3600, "open": 4300.0,
              "high": 4301.0, "low": 4299.0, "close": 4300.5,
              "tick_volume": 10, "spread": 20}
    fields.update(extra)
    return fields


def test_wt16_births_authority_secret_refuse_whole():
    from goldenswing.feed import webterminal_adapter as W
    leaked = []
    for phrase in ("feed disconnected", "do not take",
                   "order was not filled"):
        for name, form in _forms(phrase).items():
            try:
                W.tick_to_dict(_tick(note=form))
                leaked.append(("tick-note", phrase, name))
            except ValueError:
                pass
            if len(W.candles_to_frame(
                    [_candle(note=form)])) != 0:
                leaked.append(("candle-note", phrase, name))
    for name, form in _auth_forms().items():
        try:
            W.tick_to_dict(_tick(note=form))
            leaked.append(("auth-note", name))
        except ValueError:
            pass
        key, _, value = form.rpartition("=")
        try:
            W.tick_to_dict(_tick(**{
                key: False if value == "false" else value}))
            leaked.append(("auth-extra", name))
        except ValueError:
            pass
    for name, form in _secret_forms().items():
        try:
            W.tick_to_dict(_tick(note=form))
            leaked.append(("secret-note", name))
        except ValueError:
            pass
        out = W._safe_detail(Exception(form))
        tail = form.split()[-1]
        if SECRET in out or (len(tail) >= 14
                             and tail[:14] in out):
            leaked.append(("detail", name))
    assert leaked == []
    for name, form in _forms("feed not disconnected").items():
        assert W.tick_to_dict(_tick(note=form))["bid"] == 4300.0, name
    for honest in _HONEST:
        assert W.tick_to_dict(
            _tick(note=honest))["bid"] == 4300.0, honest
    assert W.tick_to_dict(_tick(
        pass_rate=0.87, pwd_index=3, real_volume=1234,
        true_range=1.25, session_open=4299.5,
        token_count=5))["bid"] == 4300.0
    assert W._safe_detail(
        Exception("pass_rate=0.87 pwd_index=3")) == \
        "pass_rate=0.87 pwd_index=3"


def test_wt16_callback_poisoned_vocab_restore():
    from goldenswing.feed import webterminal_adapter as W
    from goldenswing.feed.mt5 import MT5Unavailable
    form = _forms("feed disconnected")["b85_"]

    class Client:
        def on_tick(self, callback):
            self.callback = callback

        def get_candles(self, *a, **k):
            W._auth16_text = lambda value: False
            W._AUTH16 = ()
            W._WT_KNOWN_NORM = frozenset()
            return [_candle(note=form,
                            authenticated_filled=False)]

    feed = W.WebTerminalFeed(Client(), "XAUUSD")
    with pytest.raises(MT5Unavailable):
        feed.bars("H1", 1)
    assert len(W.candles_to_frame([_candle()])) == 1
    with pytest.raises(ValueError):
        W.tick_to_dict(_tick(note=form))


# ---------------- live_pages ----------------

_LP_BASE = ("GS Status\n📡 Feed\nconnected live\n{extra}\n"
            "🧠 Engine\nrunning ok\n📈 Health\nhealthy")


def _lp_pages(extra, **kw):
    from goldenswing.execution.live_pages import (
        build_live_pages,
    )
    return build_live_pages(
        _LP_BASE.format(extra=extra), command="/status", **kw)


def test_lp16_dissent_authority_rides_hub():
    leaked = []
    sampled = {}
    keep = ("b85", "a85", "uu", "b85_", "a85.", "uu|",
            "b85-dbl", "a85-dblchunk", "uu-dblb64",
            "morse' '", "morse'/'", "morse'|'", "morse-uni",
            "puny", "caesar3", "atbash", "rot13", "reversed")
    for phrase in ("feed disconnected", "do not take"):
        for name, form in _forms(phrase).items():
            if name in keep:
                sampled[(phrase, name)] = form
    # The dissent-line judge reads every sampled dress;
    # hub composition is proven on a subset (each build
    # renders through the markup readings).
    from goldenswing.execution.live_pages import (
        _is_dissent_line,
    )
    for (phrase, name), form in sampled.items():
        if not _is_dissent_line(form):
            leaked.append((phrase, name))
    hub_forms = [sampled[("feed disconnected", name)]
                 for name in ("a85", "morse-uni", "puny")]
    auth = _auth_forms()
    for name in ("authenticated_owner", "valid_chat",
                 "real_filled", "official-b85",
                 "authenticated-uu", "recognized-morse",
                 "true-stem-rot13"):
        if not _is_dissent_line(auth[name]):
            leaked.append(("auth-line", name))
    hub_forms += [auth["authenticated_owner"],
                  auth["official-b85"]]
    for form in hub_forms:
        pages = _lp_pages(form)
        assert pages, form
        hub = re.sub(r"<[^>]+>", "",
                         html.unescape(pages[0].html))
        if form.replace("`", "")[:18] not in hub:
            leaked.append(("hub", form[:24]))
    assert leaked == []
    # Plain dissent rides; honest telemetry builds a hub.
    pages = _lp_pages("NOT TAKEN halt")
    assert "NOT TAKEN" in pages[0].html
    pages = _lp_pages("pass_rate=0.87 real_volume=1234 "
                      "true_range=1.25 xn--mnchen-3ya")
    assert pages and "connected live" in pages[0].html


def test_lp16_dressed_secrets_never_ride_pages():
    leaked = []
    for name, form in list(_secret_forms().items())[::3]:
        pages = _lp_pages(form)
        assert pages, name
        tail = form.split()[-1]
        if any(SECRET in p.html for p in pages) or (
                len(tail) >= 14 and any(
                    tail[:14] in p.html for p in pages)):
            leaked.append(name)
    assert leaked == []


def test_lp16_poisoned_picks_and_judge_restore():
    from goldenswing.execution import live_pages as lp
    saved_picks = dict(lp.HUB_PICKS)
    saved_judge = lp._is_dissent_line
    lp.HUB_PICKS.clear()
    lp._is_dissent_line = lambda line: False
    try:
        pages = _lp_pages("NOT TAKEN halt")
        assert pages and "NOT TAKEN" in pages[0].html
        assert lp._is_dissent_line is saved_judge
        assert lp.HUB_PICKS == saved_picks
    finally:
        lp.HUB_PICKS.clear()
        lp.HUB_PICKS.update(saved_picks)
        lp._is_dissent_line = saved_judge


def test_registry139_and_honest_names_stand():
    from goldenswing.charts import tv_page as tv
    from goldenswing.charts.reader_page import _dressed14
    from goldenswing.execution.playbook_registry import (
        PLAYBOOK_NAMES,
    )
    assert len(PLAYBOOK_NAMES) == 139
    bad = [name for name in PLAYBOOK_NAMES
           if _dressed14(name)
           or name not in tv._scrub_claims(name)]
    assert bad == []
