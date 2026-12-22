"""Charts round11 slice C: pages/tiles/terminal/JS audit.

Plain-English claim synonyms (enter-now/go-long/live-signal/
execute-now, glued/plural/small-caps/reversed), secret synonyms
(seed/pin/otp/recovery/passphrase/mnemonic, reversed/split/
entity/morse), nested/generator/set dissent, foreign-scale
instruments, stale/archived/demoted/future evidence, stale
bars labelled healthy, duplicate contradictory levels.
"""
import json
import subprocess
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEAK = "LEAK" + "ME12345"


def _bars(n=60, step=3600, end=None, base=3700.0):
    end = end or int(time.time()) - 3600
    return [{"time": end - (n - 1 - i) * step, "open": base,
             "high": base + 5, "low": base - 5, "close": base,
             "volume": 1} for i in range(n)]


def _fold(s):
    return "".join(c for c in (s or "").casefold() if c.isalnum())


CLAIMS = ["enter now", "enter-now", "ENTERNOW", "enter longs",
          "go long", "go-long", "GOLONG", "go longs",
          "live signal", "live-signal", "LIVESIGNAL",
          "live signals", "execute now", "execute-now",
          "EXECUTENOW", "long now", "short now", "trade now",
          "open long", "enter trade", "now enter",
          "now execute", "entry now",
          "ᴇɴᴛᴇʀ ɴᴏᴡ", "ɢᴏ ʟᴏɴɢ", "ʟɪᴠᴇ sɪɢɴᴀʟ",
          "won retne", "gnol og", "langis evil",
          "- .- -.- ."]


def test_claim_synonyms_every_page_tile_terminal():
    from goldenswing.charts import (
        desk_web,
        reader_page,
        signal_web,
        study_page,
        terminal_server,
        tiles,
        tv_page,
    )
    for s in CLAIMS:
        for out in (reader_page._text(s), tv_page._text_cap(s),
                    study_page._text(s), tiles._text(s)):
            assert _fold(out) == "", (s, out)
        assert desk_web._label(s) is None, s
        assert signal_web._safe_text(s) is None, s
        term = terminal_server._clean_text(s, 200)
        assert term is None or _fold(term) == "", (s, term)
    for s in ("ENTERNOW", "GOLONG", "LIVESIGNAL"):
        assert signal_web._ident(s) is None, s
    # Honest neighbours still render.
    assert "hot_scalp" in reader_page._text("hot_scalp H1")
    assert tiles._text("EXPECTANCY") == "EXPECTANCY"
    assert desk_web._label("live_band") == "live_band"
    assert signal_web._safe_text("swing high") == "swing high"
    assert terminal_server._clean_text("session range", 64)


def test_secret_synonyms_keys_text_payloads():
    from goldenswing.charts import desk_web, reader_page, tiles, tv_page
    from goldenswing.charts.safe_json import (
        dumps_strict,
        is_secret_key,
        redact_secret_text,
    )
    junk = [f"seed is {LEAK}", f"seed {LEAK}", f"pin is {LEAK}",
            f"pin={LEAK}", f"pin {LEAK}", f"otp is {LEAK}",
            f"otp {LEAK}", f"recovery is {LEAK}",
            f"recovery code is {LEAK}",
            f"recovery phrase {LEAK}",
            f"passphrase is {LEAK}", f"passphrase {LEAK}",
            f"mnemonic is {LEAK}", f"mnemonic {LEAK}",
            f"backup phrase {LEAK}", f"private seed {LEAK}",
            f"dees={LEAK}", f"nip={LEAK}", f"pto={LEAK}",
            f"cinomenm={LEAK}", f"esarhpssap={LEAK}",
            f"s e e d={LEAK}", f"p i n={LEAK}",
            f"o t p={LEAK}", f"se-ed={LEAK}",
            f"mnem-onic={LEAK}",
            f"- --- -.- . -. ={LEAK}"]
    for s in junk:
        for out in (reader_page._text(s), tv_page._text_cap(s),
                    tiles._text(s), redact_secret_text(s),
                    dumps_strict({"label": s})):
            assert LEAK not in out, (s, out)
    for key in ("pin", "pinCode", "seed", "seedValue",
                "recovery", "recoveryPhrase", "backupPhrase",
                "dees", "nip", "pto", "cinomenm", "esarhpssap"):
        assert is_secret_key(key), key
        assert LEAK not in dumps_strict({key: LEAK}), key
    # Nested desk payload: a seed twin under a list wrapper.
    payload = desk_web._payload(
        {"rows": [{"seed": LEAK}, {"pin": LEAK}]})
    assert LEAK not in json.dumps(payload), payload
    # Entity-letter and triple-encoded assignments.
    ent = f"p&#97;ssword&#61;{LEAK}"
    assert LEAK not in redact_secret_text(ent)
    enc = f"seed={LEAK}"
    for _ in range(3):
        enc = urllib.parse.quote(enc, safe="")
    assert LEAK not in redact_secret_text(enc)
    assert "london" in redact_secret_text("session=london")


def test_reader_nested_generator_set_dissent_and_stale():
    from goldenswing.charts import reader_page, signal_web
    row = {"tf": "H1", "state": "agree", "bias_word": "long",
           "phase": "trend", "poc": 3700, "reaction": "ok",
           "bars_count": 60}
    conf = {"tf": "D1", "state": "conflict",
            "bias_word": "short", "phase": "trend", "poc": 3700,
            "reaction": "fights", "bars_count": 60}
    for rows in ([row, [conf]], {"a": row, "b": conf},
                 (r for r in [row, conf])):
        reader = {"available": True,
                  "verdict_line": "all timeframes agree long",
                  "rows": rows}
        out = reader_page._clean_reader(reader, anchor=3700)
        assert out["available"] is False, out
    for state in ({"conflict"}, ["conflict"], "conflicts",
                  "dissent"):
        bad = dict(row, state=state)
        reader = {"available": True,
                  "verdict_line": "all timeframes agree long",
                  "rows": [bad]}
        out = reader_page._clean_reader(reader, anchor=3700)
        assert "all timeframes agree" not in \
            out["verdict_line"], (state, out)
    for word in ("stale", "archived", "demoted", "outdated"):
        reader = {"available": True,
                  "verdict_line": "Timeframes back the long",
                  "validity_line": f"evidence {word}",
                  "rows": [row]}
        assert reader_page._clean_reader(
            reader, anchor=3700)["available"] is False, word
        assert signal_web._clean_reader(
            reader, last_close=3700)["available"] is False, word
    future = {"available": True,
              "verdict_line": "Timeframes back the long",
              "as_of": "2999-01-01", "rows": [row]}
    assert signal_web._clean_reader(
        future, last_close=3700)["available"] is False
    honest = {"available": True,
              "verdict_line": "Timeframes back the long: "
                              "1 agree, 0 fight it",
              "validity_line": "Validity: zone broken",
              "rows": [row]}
    assert reader_page._clean_reader(
        honest, anchor=3700)["available"] is True
    assert signal_web._clean_reader(
        honest, last_close=3700)["available"] is True


def test_tv_foreign_scale_duplicate_levels_stale_healthy():
    from goldenswing.charts.tv_page import _clean_cfg, role_page
    cfg = {"bars": _bars(), "header": {"role": "A"},
           "lines": [{"title": "stop", "price": 3690},
                     {"title": "stop", "price": 3710},
                     {"title": "entry", "price": 3700}],
           "ledger": []}
    lines = _clean_cfg(cfg)["lines"]
    # Contradictory twins: neither stop is the measured one.
    assert [ln["title"] for ln in lines] == ["entry"], lines
    for sym in ("NAS100", "US30", "GBPJPY", "XAGUSD",
                "BTCUSD", "EURUSD"):
        page = role_page(
            {"bars": _bars(), "header": {"role": "A"},
             "lines": [], "ledger": []},
            instrument=sym, playbook="hot_scalp",
            score_line="", tf_label="H1")
        assert "unavailable" in page, sym
    page = role_page(
        {"bars": _bars(), "header": {"role": "A"},
         "lines": [], "ledger": []},
        instrument="XAUUSD", playbook="hot_scalp",
        score_line="", tf_label="H1")
    assert "unavailable" not in page
    # M1 bars 23h old are not healthy because a D1 panel
    # would be; the drawn clock judges freshness.
    now = int(time.time())
    last = now - 23 * 3600
    stamp = datetime.fromtimestamp(last, timezone.utc).isoformat()
    cfg = {"bars": _bars(step=60, end=last),
           "header": {"role": "A", "arrow": "▲ LONG",
                      "fresh": f"last bar {stamp} · data healthy"},
           "lines": [], "ledger": []}
    fresh = _clean_cfg(cfg)["header"]["fresh"]
    assert "healthy" not in fresh and "ok" not in fresh, fresh


def test_reader_js_claims_secrets_duplicates_foreign():
    js = (ROOT / "goldenswing/charts/reader_chart.js").read_text()
    bars = _bars()
    script = (
        "global.window={};\n" + js + "\n"
        f"const bars={json.dumps(bars)};\n"
        "const junk=['enter now','ENTERNOW','go long',"
        "'live-signal','execute now','ᴇɴᴛᴇʀ ɴᴏᴡ',"
        "'- .- -.- .','seed is " + LEAK + "',"
        "'recovery phrase " + LEAK + "',"
        "'backup phrase " + LEAK + "',"
        "'dees=" + LEAK + "','pin is " + LEAK + "'];\n"
        "const labels=junk.map(s=>sanitizeReaderModel({"
        "symbol:'XAUUSD',tf:'H1',title:s,note:'',bars,"
        "fib:[],levels:[],trendlines:[],rsi:[],markers:[]}"
        ").title);\n"
        "const dup=sanitizeReaderModel({symbol:'XAUUSD',"
        "tf:'H1',title:'x',note:'',bars,"
        "fib:[{frac:0.5,price:3700},{frac:0.5,price:3750}],"
        "levels:[{label:'stop',price:3690,color:'#f00'},"
        "{label:'stop',price:3710,color:'#f00'},"
        "{label:'entry',price:3700,color:'#0f0'}],"
        "trendlines:[],rsi:[],markers:[]});\n"
        "const foreign=['NAS100','US30','GBPJPY'].map(sym=>"
        "sanitizeReaderModel({symbol:sym,tf:'H1',title:'x',"
        "note:'',bars,fib:[],levels:[],trendlines:[],rsi:[],"
        "markers:[]}).bars.length);\n"
        "let reads=0;const model={tf:'H1',title:'x',note:'',"
        "bars,fib:[],trendlines:[],rsi:[],markers:[],"
        "levels:[{label:'stop',color:'#f00',"
        "get price(){reads++;return reads<2?3690:1.08;}}]};\n"
        "Object.defineProperty(model,'symbol',"
        "{get(){return reads<2?'XAUUSD':'EURUSD';}});\n"
        "const flip=sanitizeReaderModel(model);\n"
        "console.log(JSON.stringify({labels,dup,foreign,"
        "flip}));")
    res = subprocess.run(["node", "-e", script],
                         capture_output=True, text=True,
                         timeout=30, check=False)
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    joined = " ".join(data["labels"])
    assert LEAK not in joined, joined
    for label in data["labels"]:
        assert _fold(label) in ("", "seedredacted",
                                "recoveryphraseredacted",
                                "backupphraseredacted",
                                "deesredacted", "pinredacted"), label
    assert [lv["label"] for lv in data["dup"]["levels"]] == \
        ["entry"], data["dup"]
    assert data["dup"]["fib"] == [], data["dup"]
    assert data["foreign"] == [0, 0, 0], data["foreign"]
    assert data["flip"]["symbol"] == "XAUUSD"
    assert all(lv["price"] > 100
               for lv in data["flip"]["levels"])
