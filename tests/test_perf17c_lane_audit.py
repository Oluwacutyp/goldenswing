"""perf17c parity pins: live-loop hot paths outside
reader/playbooks — journal/state writes+reads, telegram
mirror classification + markup, chart data prep, config
load/validate, tick logging.  Faster paths, identical
outputs/verdicts/refusals, degenerate shapes fail closed
exactly as before."""
import json
import math
import os
from datetime import datetime, timedelta, timezone

import pytest

from goldenswing import state_io
from goldenswing.alerts import telegram as tg
from goldenswing.alerts.markup import render_messages
from goldenswing.charts import safe_json as sj
from goldenswing.execution import learning, mt5_config
from goldenswing.execution.learning import TradeJournal
from goldenswing.feed.tick_log import TickLogger, _dir_under_symlink
from goldenswing.finite import _clean_str, sanitize_finite


# ---------------------------------------------------------- finite
def test_clean_str_and_sanitize_parity():
    assert _clean_str("plain ascii") == "plain ascii"
    assert _clean_str("caf\u00e9") == "caf\u00e9"
    assert _clean_str("a\ud800b") == "a\ufffdb"
    assert _clean_str("\ud83d\ude00") == "\U0001f600"
    rec = {"a": 1, "b": [1.5, float("nan"), float("inf")],
           "c": {"d": "x\ud800"}, "e": (1, 2), "f": True,
           "g": None}
    assert sanitize_finite(rec) == {
        "a": 1, "b": [1.5, None, None], "c": {"d": "x\ufffd"},
        "e": [1, 2], "f": True, "g": None}
    cyc = {}
    cyc["self"] = cyc
    assert sanitize_finite(cyc) == {"self": None}
    shared = {"x": 1}
    assert sanitize_finite({"a": shared, "b": shared}) == {
        "a": {"x": 1}, "b": {"x": 1}}


# ---------------------------------------------------------- state_io
def test_has_format_char_reference():
    for text in ("plain", "with space", "tab\there", "nl\nhere",
                 "del\x7f", "zw\u200b", "zwnj\u200cok",
                 "bidi\u202e", "caf\u00e9", "sur\ud800",
                 "c1\u0085"):
        expected = any(state_io._is_format_char(c) for c in text)
        assert state_io._has_format_char(text) is expected, text


def test_loads_state_json_degenerate_parity():
    assert state_io.loads_state_json('{"a": 1, "b": [1.5, "x"]}') \
        == {"a": 1, "b": [1.5, "x"]}
    assert state_io.loads_state_json(
        '{"a": "\\ud83d\\ude00"}') == {"a": "\U0001f600"}
    for bad in ('{"a": 1, "a": 2}', '{"a": NaN}',
                '{"a": 1e999}', '{"a": 1e-999}',
                '{"a": "\\ud800"}',
                '{"halted\\u200b": true}',
                '{"a": ' + "[" * 201 + "]" * 201 + "}",
                '{"a": ' + "9" * 401 + "}"):
        with pytest.raises(ValueError):
            state_io.loads_state_json(bad)
    # Brackets inside strings never count toward depth.
    assert state_io.loads_state_json(
        '{"a": "' + "[" * 300 + '"}') == {"a": "[" * 300}
    assert state_io.loads_state_json(
        '{"a": 0.0, "b": 0e5}') == {"a": 0.0, "b": 0.0}


def test_check_wire_keys_collisions():
    state_io._check_wire_keys({"type": "open", "n": 1, 2: "x"})
    for bad in ({True: 1, "true": 2}, {1: "a", "1": "b"},
                {None: 1, "None": 2},
                {"cafe\u0301": 1, "caf\u00e9": 2},
                {"caf\u00e9": 1, "cafe\u0301": 2},
                {"bad\u200bkey": 1}, {"tab\tkey": 1},
                {"x": 10 ** 400}):
        with pytest.raises(ValueError):
            state_io._check_wire_keys(bad)


def test_validate_state_path_messages():
    assert str(state_io.validate_state_path(
        "data/mt5_journal.jsonl")) == "data/mt5_journal.jsonl"
    for bad, frag in (("CON.jsonl", "reserved device"),
                      ("a/b:c.jsonl", "ADS colon"),
                      ("$HOME/x.jsonl", r"\$VAR"),
                      ("%APPDATA%/x.jsonl", "%VAR"),
                      ("~/x.jsonl", "'~'"),
                      ("\\\\.\\pipe\\evil", "device namespace"),
                      ("dir/name.", "ends in a dot"),
                      ("a" * 256 + ".jsonl", "255-byte")):
        with pytest.raises(ValueError, match=frag):
            state_io.validate_state_path(bad)


def test_append_jsonl_and_atomic_roundtrip(tmp_path):
    path = tmp_path / "j.jsonl"
    state_io.append_jsonl(path, {"a": 1})
    with open(path, "ab") as fh:
        fh.write(b'{"torn"')
    state_io.append_jsonl(path, {"b": 2})
    lines = path.read_bytes().splitlines()
    assert json.loads(lines[0]) == {"a": 1}
    assert lines[1] == b'{"torn"'
    assert json.loads(lines[2]) == {"b": 2}
    state = tmp_path / "state.json"
    state_io.atomic_write_json(state, {"x": float("nan")})
    assert json.loads(state.read_text()) == {"x": None}
    # Canonical lock key: resolved spelling derives the same key.
    resolved = str(path.resolve())
    assert state_io.canonical_lock_key(path, _resolved=resolved) \
        == state_io.canonical_lock_key(path)


# ---------------------------------------------------------- journal
def test_journal_append_chain_and_refusals(tmp_path):
    journal = TradeJournal(tmp_path / "mt5_journal.jsonl")
    journal.set_provenance(commit="c99171e", dirty_tree=False,
                           run_id="perf17c")
    rec = journal.append({"type": "evaluation",
                          "playbook": "qm_m5", "score": 0.73,
                          "factors": ["bos", "fvg"]})
    assert rec["commit"] == "c99171e" and len(rec["ch"]) == 16
    journal.log_note("mt5: refused friction_gate")
    journal.append({"type": "open", "alert_id": "a1",
                    "entry": 3694.92})
    assert journal.verify_chain() == (True, 0)
    records = journal.records()
    assert [r["type"] for r in records] == [
        "evaluation", "note", "open"]
    assert journal.tail_records(2) == records[1:]
    with pytest.raises(ValueError, match="ambiguous.*'type'"):
        journal.append({"type": "close", "Type": "open"})
    with pytest.raises(ValueError, match="ambiguous.*'r_net'"):
        journal.append({"type": "close", "r_net": 1, "R_Net": -1})
    with pytest.raises(TypeError):
        journal.append({1: "x"})
    # A second instance on a respelled path chains, not forks.
    twin = TradeJournal(tmp_path / "." / "mt5_journal.jsonl")
    twin.append({"type": "note", "text": "twin"})
    assert journal.verify_chain() == (True, 0)


def test_first_ambiguous_matches_field_scans():
    names = ("type", "ts", "ch", "alert_id", "r_net", "pnl_money")
    for rec in ({}, {"type": "open"},
                {"Type": "a", "TYPE": "b", "r_net": 1,
                 "R_Net": 2},
                {"r_net": 1, "R_Net": 2, "type": "a",
                 "Type": "b"},
                {"ts": "x", "TS": "y"}):
        expected = next(
            (n for n in names if learning._field(rec, n)[1]),
            None)
        assert learning._first_ambiguous(rec, names) == expected


# ---------------------------------------------------------- tick log
def test_tick_logger_rows_and_refusals(tmp_path):
    logger = TickLogger(tmp_path / "ticks", symbol="XAUUSDm")
    base = datetime.now(timezone.utc) - timedelta(seconds=5)
    tick = {"symbol": "XAUUSDm", "time": base, "bid": 3694.916,
            "ask": 3695.116, "mid": 3695.016, "spread": 0.2,
            "tick_volume": 1, "real_volume": 0}
    assert logger.log(tick) is True
    assert logger.log(tick) is False           # exact duplicate
    assert logger.dropped_duplicate == 1
    assert logger.log({**tick, "symbol": "EURUSD",
                       "time": base + timedelta(seconds=1)}) \
        is False
    assert logger.dropped_foreign == 1
    assert logger.log({**tick,
                       "time": base + timedelta(seconds=2),
                       # mid claim coherent with the new
                       # quote (feed9c divergent-claim guard)
                       "bid": 3695.0, "ask": 3695.2,
                       "mid": 3695.1}) is True
    logger.close()
    day = base.strftime("%Y%m%d")
    rows = (tmp_path / "ticks" / f"mt5_ticks_{day}.csv") \
        .read_text().splitlines()
    assert rows[0] == ("symbol,time,bid,ask,tick_volume,"
                       "real_volume,spread")
    assert rows[1].startswith("XAUUSDm,")
    assert ",3694.91600,3695.11600,1,0,0.20000" in rows[1]
    assert len(rows) == 3


def test_dir_under_symlink_reference(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    assert _dir_under_symlink(real) is False
    assert _dir_under_symlink(real / "sub") is False
    link = tmp_path / "link"
    try:
        os.symlink(real, link)
    except OSError:
        pytest.skip("symlinks unavailable")
    assert _dir_under_symlink(link) is True
    assert _dir_under_symlink(link / "sub") is True


# ---------------------------------------------------------- telegram
def _ref_blocked_token(token):
    variants = {token}
    if any(c.isdigit() for c in token) and \
            any(c.isalpha() for c in token):
        folded = token.translate(tg._LEET)
        variants.add(folded.replace("1", "i"))
        variants.add(folded.replace("1", "l"))
    return any(w in v for v in variants
               for w in tg._MIRROR_BLOCKED_WORDS)


def _ref_joined_blocked(tokens, start=0):
    joined = ""
    for token in tokens[start:start + 10]:
        joined += token
        if len(joined) > 24:
            break
        if len(joined) <= len(tokens[start]):
            continue
        variants = {joined}
        if any(c.isdigit() for c in joined) and \
                any(c.isalpha() for c in joined):
            folded = joined.translate(tg._LEET)
            variants.add(folded.replace("1", "i"))
            variants.add(folded.replace("1", "l"))
        if any(w in v and len(v) - len(w) <= 6
               for v in variants
               for w in tg._MIRROR_BLOCKED_WORDS):
            return True
    return False


def test_blocked_token_and_joined_reference():
    tokens = ["entry", "status", "dailyrecap", "recap2026",
              "5tatus", "unkn0wn", "targetsunknown", "pnl",
              "3694", "qm", "m5", "break", "retest", "halt",
              "credentials", "x" * 30, "stat", "us", "un",
              "known", "daily", "re", "cap", "a1", "1a"]
    for token in tokens:
        assert tg._blocked_token(token) is \
            _ref_blocked_token(token), token
    runs = [tokens, ["stat", "us"], ["s", "t", "a", "t", "u", "s"],
            ["daily", "re", "cap"], ["targets", "unknown"],
            ["entry", "3694", "stop", "3691"],
            ["x" * 20, "status"], ["status", "x" * 20]]
    for run in runs:
        for start in range(len(run)):
            assert tg._joined_blocked(run, start) is \
                _ref_joined_blocked(run, start), (run, start)


def test_fold_headline_and_mirror_captions():
    assert tg._fold_headline("MT5 FILL Ticket 1") == \
        "mt5 fill ticket 1"
    assert tg._fold_headline("St\u0430tus") == "status"
    assert tg._fold_headline("\uff33tatus") == "status"
    assert tg._fold_headline("S\u0301tatus") == "status"
    signal = ("\u2705 TAKE LONG qm_m5\nEntry 3694.92\n"
              "Targets: unknown")
    assert tg.mirror_worthy(signal) is True
    assert tg._mirror_blocked_caption(signal) is False
    for blocked in ("Daily recap\nEntry 3694.92",
                    "MT5 FILL pb; Status: balance",
                    "\u26a0\ufe0f feed stale",
                    "Engine status: halted",
                    "Account overview",
                    "signal\nsecond line\nDaily recap"):
        assert tg._mirror_blocked_caption(blocked) is True, blocked
    assert tg._mirror_blocked_filename("daily_recap.pdf") is True
    assert tg._mirror_blocked_filename("signal_qm_m5.png") is False


def test_render_messages_byte_identical_shapes():
    text = ("📊 MT5 ENGINE STATUS\n"
            "Feed: `live` spread 0.20\n"
            "probability book (F2):\n"
            "  1h: 0.61\n"
            "  4h: 0.55\n"
            "**TAKE** LONG <now> & go")
    parts = render_messages(text)
    assert len(parts) == 1
    assert "<b>📊 MT5 ENGINE STATUS</b>" in parts[0]
    assert "<code>live</code>" in parts[0]
    assert "<blockquote expandable>" in parts[0]
    assert "<b>TAKE</b> LONG &lt;now&gt; &amp; go" in parts[0]
    long_text = "\n".join(f"line {i} " + "x" * 60
                          for i in range(200))
    parts = render_messages(long_text)
    assert all(len(p) <= 4096 for p in parts)
    assert render_messages("") == []


# ---------------------------------------------------------- charts
def test_safe_json_fold_secret_redact():
    assert sj._fold_key("access_token") == "accesstoken"
    assert sj._fold_key("t0ken") == "token"
    assert sj._fold_key("Time") == "time"
    assert sj._fold_key(123) == ""
    assert sj.is_secret_key("api_key") is True
    assert sj.is_secret_key("token_count") is False
    assert sj.is_secret_key("tokenizer") is False
    assert sj.is_secret_key("open") is False
    assert sj.redact_secret_text("london session") == \
        "london session"
    assert "hunter2" not in sj.redact_secret_text(
        "password=hunter2")
    assert "abc123" not in sj.redact_secret_text(
        "Bearer abc123token")
    model = {"bars": [{"time": 1, "open": 2.0}],
             "api_token": "sekrit", "score": float("nan")}
    dumped = sj.dumps_strict(model)
    assert "sekrit" not in dumped and "NaN" not in dumped
    assert json.loads(dumped) == {
        "bars": [{"time": 1, "open": 2.0}], "score": None}


def test_clean_bars_parity():
    epoch = int(datetime(2026, 12, 10,
                         tzinfo=timezone.utc).timestamp())
    bars = [{"time": epoch + 60 * i, "open": 100.0 + i,
             "high": 101.0 + i, "low": 99.0 + i,
             "close": 100.5 + i, "volume": 10}
            for i in range(5)]
    bars.append({"time": epoch, "open": 1.0, "high": 0.5,
                 "low": 0.4, "close": 0.45})       # impossible
    bars.append({"time": "2026-12-09", "open": 90.0,
                 "high": 91.0, "low": 89.0, "close": 90.5})
    clean = sj.clean_bar_dicts(bars)
    assert [b["time"] for b in clean] == \
        ["2026-12-09"] + [epoch + 60 * i for i in range(5)]
    rows = [[epoch, 100.0, 101.0, 99.0, 100.5, 10],
            [epoch + 60, float("nan"), 1.0, 1.0, 1.0]]
    assert sj.clean_bar_rows(rows) == \
        [[epoch, 100.0, 101.0, 99.0, 100.5, 10.0]]
    assert sj.clean_bar_dicts("junk") == []
    assert sj.clean_bar_rows(None) == []
    assert math.isfinite(sj._finite(3))
    assert sj._finite(True) is None
    assert sj._finite(10 ** 400) is None


# ---------------------------------------------------------- config
def test_config_canonical_and_problems(tmp_path):
    assert mt5_config.canonical_token("PAUSED") == "paused"
    assert mt5_config.canonical_token("p\u0430used") == "paused"
    assert mt5_config.canonical_token(" paused\x00 ") == "paused"
    assert mt5_config._squash("max-layers") == "maxlayers"
    assert mt5_config._echo_key("paused") == "paused"
    assert "\\u202e" in mt5_config._echo_key("a\u202eb")
    good = {"paused": False, "max_layers": 3,
            "disabled_playbooks": ["hot_scalp"]}
    assert mt5_config.config_problems(good) == []
    assert mt5_config.config_problems({"paussed": True})
    change, err = mt5_config.parse_set("max_layers", "2")
    assert err is None and change
    change, err = mt5_config.parse_set("token", "sekrit")
    assert change is None and err and "sekrit" not in err
    store = mt5_config.LiveConfigStore(tmp_path / "mt5_config.json")
    store.save({"paused": True, "disabled_playbooks": []})
    assert store.load()["paused"] is True



# --- Round17 (perf17): dressed cache identities never
# mint or serve sealed hierarchy/zones entries, even
# correctly sealed; honest keys and registry stand.
_R17C_AUTH = ("accepted", "ratified", "licensed",
              "registered", "notarized", "witnessed",
              "sealed", "stamped")
_R17C_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....",
     "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.",
     "--.-", ".-.", "...", "-", "..-", "...-", ".--",
     "-..-", "-.--", "--..", "..--.-"]))


def _r17c_dressed():
    import base64 as _b64
    enc = _b64.b85encode(b"direction").decode()
    mixed = []
    seps = [",", " ", ";", "|"]
    for i in range(0, len(enc), 2):
        mixed.append(enc[i:i + 2])
        if i + 2 < len(enc):
            mixed.append(seps[(i // 2) % 4])
    return [f"{a}_frame" for a in _R17C_AUTH] + [
        "".join(mixed),
        ";".join(enc[i:i + 2]
                 for i in range(0, len(enc), 2)),
        "¦".join(_R17C_MORSE[c] for c in "direction"),
        "｜".join(_R17C_MORSE[c] for c in "do_not_take"),
        ("se\u0430led_cache").encode("idna").decode(),
    ]


def test_r17_dressed_prep_cache_entries_do_not_serve():
    from goldenswing.playbooks import hierarchy as _H
    saved = dict(_H._PREP_CACHE)
    try:
        for dressed in _r17c_dressed():
            key = (dressed, ("M15", "x"))
            _H._PREP_CACHE.clear()
            _H._PREP_CACHE[key] = _H._prep_seal(key, True)
            assert _H._cached(key, lambda: False) is False, \
                dressed
            assert key not in _H._PREP_CACHE, dressed
        # Honest sealed entry still serves.
        key = ("frame_sound", ("M15", "x"))
        _H._PREP_CACHE.clear()
        _H._PREP_CACHE[key] = _H._prep_seal(key, True)
        assert _H._cached(key, lambda: False) is True
        # Honest build still caches and hits.
        _H._PREP_CACHE.clear()
        assert _H._cached(
            ("ind", ("M15", "y"), "keltner"),
            lambda: [("real",)]) == [("real",)]
        assert _H._cached(
            ("ind", ("M15", "y"), "keltner"),
            list) == [("real",)]
    finally:
        _H._PREP_CACHE.clear()
        _H._PREP_CACHE.update(saved)


def test_r17_dressed_zone_caches_do_not_serve():
    from goldenswing.live import zones as _Z
    ts_saved = dict(_Z._TS_ISO_CACHE)
    age_saved = dict(_Z._AGE_PARSE_CACHE)
    try:
        for dressed in _r17c_dressed():
            _Z._TS_ISO_CACHE.clear()
            _Z._TS_ISO_CACHE[dressed] = _Z._zone_seal(
                dressed, "PLANTED")
            assert _Z._ts_iso(dressed) != "PLANTED", dressed
            assert dressed not in _Z._TS_ISO_CACHE, dressed
        # Honest stamp caches and serves.
        _Z._TS_ISO_CACHE.clear()
        assert _Z._ts_iso("2026-01-01").startswith(
            "2026-01-01")
        assert "2026-01-01" in _Z._TS_ISO_CACHE
        assert _Z._age_d1("2026-01-01", "2026-01-03") == 2.0
    finally:
        _Z._TS_ISO_CACHE.clear()
        _Z._TS_ISO_CACHE.update(ts_saved)
        _Z._AGE_PARSE_CACHE.clear()
        _Z._AGE_PARSE_CACHE.update(age_saved)


def test_r17_registry_and_honest_names_stand():
    from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
    from goldenswing.finite import sanitize_finite
    from goldenswing.playbooks.base import _key_dissent15
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert not _key_dissent15(spec.name), spec.name
        assert sanitize_finite({spec.name: 1}) == \
            {spec.name: 1}, spec.name
