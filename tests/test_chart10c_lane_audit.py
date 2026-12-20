"""Charts round10 slice C: pages/intelligence degenerate audit.

New shapes after round9: header/cookie/Basic/is-form and
split/reversed secret dress, plural/small-caps/compound claim
vocabulary, tile labels carrying verdicts, Decimal/Fraction
module-spoof hair boundaries, reader evidence revoked/expired
or dissent hidden past the row cap, a fresh stamp incoherent
with the drawn bars' own clock, and reader-JS getter TOCTOU.
"""
import json
import subprocess
import time
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEAK = "LEAK" + "ME12345"


def _bars(n=60, step=3600, end=None, base=3700.0):
    end = end or int(time.time()) - 3600
    return [{"time": end - (n - 1 - i) * step, "open": base,
             "high": base + 5, "low": base - 5, "close": base,
             "volume": 1} for i in range(n)]


# --- secret dress: header / cookie / Basic / is-form / split ----
def test_secret_dress_header_cookie_basic_is_split_reversed():
    from goldenswing.charts import reader_page, study_page, tiles, tv_page
    from goldenswing.charts.safe_json import (
        dumps_strict,
        is_secret_key,
        redact_secret_text,
    )
    junk = [
        f"auth header {LEAK}", f"authorization header {LEAK}",
        f"session cookie {LEAK}", f"Basic {LEAK}",
        f"api key is {LEAK}", f"private key is {LEAK}",
        f"token is {LEAK}", f"secret is {LEAK}",
        f"cookie is {LEAK}", f"password-is-{LEAK}",
        f"to-ken={LEAK}", f"se-cret={LEAK}", f"pass.word={LEAK}",
        f"yekipa={LEAK}", f"eikooc={LEAK}", f"redearb {LEAK}",
        f"Cookie: theme=dark; session={LEAK}",
        f"Set-Cookie: a=1; session={LEAK}; Path=/",
        f"sid={LEAK}", f"sessionid is {LEAK}",
    ]
    for s in junk:
        for out in (reader_page._text(s), tv_page._text_cap(s),
                    study_page._text(s), tiles._text(s),
                    redact_secret_text(s),
                    dumps_strict({"label": s})):
            assert LEAK not in out, (s, out)
    for key in ("authHeader", "sessionValue", "sid", "yekipa",
                "eikooc", "redearb", "clientId", "client_id"):
        assert is_secret_key(key), key
        assert LEAK not in dumps_strict({key: LEAK}), key
    # Honest neighbours still render.
    assert "london" in dumps_strict({"session": "london"})
    assert "london" in redact_secret_text("session=london")
    assert "hot_scalp" in reader_page._text("hot_scalp H1")


def test_desk_signal_labels_secret_and_claim_synonyms():
    from goldenswing.charts import desk_web, signal_web
    for s in (f"Basic {LEAK}", "guarantees", "goldens",
              "100 wins", "never loses", "sure thing",
              "client id", "auth header"):
        assert desk_web._label(s) is None, s
    for s in (f"Basic {LEAK}", f"client id {LEAK}",
              "guarantees", "goldens", "100 wins",
              "never loses", "sure thing", "scores 9999"):
        assert signal_web._safe_text(s) is None, s
    for s in ("GOLDENS", "guarantees", "authheader"):
        assert signal_web._ident(s) is None, s
    assert desk_web._label("hot_scalp") == "hot_scalp"
    assert signal_web._safe_text("swing high") == "swing high"


# --- claim vocabulary: plural / small-caps / compound ----------
def test_claim_plural_smallcaps_compound_and_tiles():
    from goldenswing.charts import reader_page, tiles, tv_page
    junk = ["guarantees", "goldens", "ᴛᴀᴋᴇ", "ᴛᴀᴋᴇs",
            "take-now", "take_now", "TAKENOW", "100% wins",
            "scores 9999", "score=9999x"]
    for s in junk:
        for out in (reader_page._text(s), tv_page._text_cap(s),
                    tiles._text(s)):
            if not s.startswith("scores"):
                assert s.split()[0].strip("=:").upper() not in \
                    out.upper(), (s, out)
            assert "9999" not in out, (s, out)
    for s in ("TAKE NOW", "GOLDEN guaranteed", "score 9999"):
        assert "TAKE" not in tiles._text(s).upper()
        assert "GOLDEN" not in tiles._text(s).upper()
        assert "9999" not in tiles._text(s)
    assert "79" in tv_page._text_cap("Score 79 hot_scalp")
    assert tiles._text("EXPECTANCY") == "EXPECTANCY"


# --- Decimal / Fraction spoof + hair boundaries ------------------
def test_decimal_fraction_spoof_and_pf_hair():
    from goldenswing.charts import signal_web
    from goldenswing.charts.safe_json import dumps_strict

    class Spoof(Fraction):
        __module__ = "fractions"

        def __float__(self):
            return 3700.0

    class EvilDec(Decimal):
        def __float__(self):
            return 3700.0

    class NpSpoof:
        __module__ = "numpy"

        def __float__(self):
            return 3700.0

    assert signal_web._exact(Spoof(1, 100)) in (None, 0.01)
    assert signal_web._exact(NpSpoof()) is None
    assert "3700" not in dumps_strict({"v": Spoof(1, 100)})
    assert "3700" not in dumps_strict({"v": EvilDec("1.08")})
    assert "3700.5" in dumps_strict({"v": Decimal("3700.5")})
    # A hair under the 1.50 PF rule line never dresses as it.
    assert not signal_web._fmt_pf(1.4999999999).startswith("1.50")
    assert signal_web._fmt_pf(1.5) == "1.50"


# --- reader evidence revoked / dissent past the cap -------------
def test_reader_evidence_revoked_and_truncated_dissent():
    from goldenswing.charts import reader_page, signal_web
    row = {"tf": "H1", "state": "agree", "bias_word": "long",
           "phase": "trend", "poc": 3700, "reaction": "ok",
           "bars_count": 60}
    for word in ("revoked", "void", "expired", "withdrawn",
                 "superseded", "retracted", "cancelled",
                 "annulled", "rescinded", "ᴇxᴘɪʀᴇᴅ"):
        reader = {"available": True,
                  "verdict_line": "Timeframes back the long",
                  "validity_line": f"evidence {word}",
                  "rows": [row]}
        out = reader_page._clean_reader(reader, anchor=3700)
        assert out["available"] is False, (word, out)
        assert "back the long" not in out["verdict_line"]
        out2 = signal_web._clean_reader(reader, last_close=3700)
        assert out2["available"] is False, (word, out2)
    # Dissent past the row cap / duplicate-TF dissent: the
    # agree-only head must not present as the whole evidence.
    rows = [dict(row) for _ in range(50)] + [
        {"tf": "D1", "state": "conflict", "bias_word": "short",
         "phase": "trend", "poc": 3700, "reaction": "fights",
         "bars_count": 60}]
    reader = {"available": True,
              "verdict_line": "all timeframes agree long",
              "rows": rows}
    out = reader_page._clean_reader(reader, anchor=3700)
    assert out["available"] is False, out
    out2 = signal_web._clean_reader(
        {"available": True,
         "verdict_line": "all timeframes agree long",
         "rows": [dict(row) for _ in range(20)] + [rows[-1]]},
        last_close=3700)
    assert out2["available"] is False, out2
    # Visible conflict beside an all-agree verdict claim.
    reader3 = {"available": True,
               "verdict_line": "all timeframes agree long",
               "rows": [row, rows[-1]]}
    out3 = reader_page._clean_reader(reader3, anchor=3700)
    assert "all timeframes agree" not in out3["verdict_line"]
    # Honest reader still renders, broken-zone dissent included.
    honest = {"available": True,
              "verdict_line": "Timeframes back the long: "
                              "1 agree, 0 fight it",
              "validity_line": "Validity: zone broken",
              "rows": [row]}
    out4 = reader_page._clean_reader(honest, anchor=3700)
    assert out4["available"] is True and out4["rows"]


# --- fresh stamp vs drawn-bar clock ------------------------------
def test_fresh_stamp_incoherent_with_drawn_clock():
    from goldenswing.charts.tv_page import _clean_cfg
    now = int(time.time())
    last = now - 47 * 3600
    stamp = datetime.fromtimestamp(
        last, timezone.utc).isoformat()
    cfg = {"bars": _bars(step=60, end=last),
           "header": {"role": "A", "arrow": "▲ LONG",
                      "fresh": f"last bar {stamp} · data healthy"},
           "lines": [], "ledger": []}
    fresh = _clean_cfg(cfg)["header"]["fresh"]
    assert "healthy" not in fresh and "ok" not in fresh, fresh
    # Stamp an hour past the last M1 bar is not that bar.
    last = now - 3600
    stamp = datetime.fromtimestamp(
        last + 3540, timezone.utc).isoformat()
    cfg = {"bars": _bars(step=60, end=last),
           "header": {"role": "A", "arrow": "▲ LONG",
                      "fresh": f"last bar {stamp} · data healthy"},
           "lines": [], "ledger": []}
    assert _clean_cfg(cfg)["header"]["fresh"] == ""
    # Honest recent stamp stays healthy.
    stamp = datetime.fromtimestamp(
        last, timezone.utc).isoformat()
    cfg["header"]["fresh"] = f"last bar {stamp} · data healthy"
    assert "healthy" in _clean_cfg(cfg)["header"]["fresh"]


# --- reader JS: getter TOCTOU + secret/claim dress --------------
def test_reader_js_getter_toctou_and_dress():
    js = (ROOT / "goldenswing/charts/reader_chart.js").read_text()
    now = int(time.time())
    bars = _bars(end=now - 3600)
    script = (
        "global.window={};\n" + js + "\n"
        f"const bars={json.dumps(bars)};\n"
        "let symReads=0, priceReads=0;\n"
        "const model={tf:'H1',title:'x',note:'',bars,"
        "fib:[],trendlines:[],rsi:[],markers:[],"
        "levels:[{label:'stop',color:'#f00',"
        "get price(){priceReads++;return priceReads<2?3690:1.08;}}]};\n"
        "Object.defineProperty(model,'symbol',"
        "{get(){symReads++;return symReads<2?'XAUUSD':'EURUSD';}});\n"
        "const out=sanitizeReaderModel(model);\n"
        "const junk=['auth header " + LEAK + "',"
        "'Basic " + LEAK + "','api key is " + LEAK + "',"
        "'yekipa=" + LEAK + "','to-ken=" + LEAK + "',"
        "'Cookie: a=1; session=" + LEAK + "',"
        "'guarantees','goldens','scores 9999'];\n"
        "const labels=junk.map(s=>sanitizeReaderModel({"
        "symbol:'XAUUSD',tf:'H1',title:s,note:'',bars,"
        "fib:[],levels:[],trendlines:[],rsi:[],markers:[]}).title);\n"
        "console.log(JSON.stringify({out,labels}));")
    res = subprocess.run(["node", "-e", script],
                         capture_output=True, text=True,
                         timeout=30, check=False)
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    out = data["out"]
    # Symbol checked as gold must be the symbol drawn, and a
    # level price checked in-scale must be the price drawn.
    assert out["symbol"] == "XAUUSD", out
    assert all(lv["price"] > 100 for lv in out["levels"]), out
    joined = " ".join(data["labels"])
    assert LEAK not in joined, joined
    assert "guarantees" not in joined and "goldens" not in joined
    assert "9999" not in joined


# --- composed hostile page secret-free, honest renders ----------
def test_composed_hostile_secret_free_honest_renders(tmp_path):
    import pandas as pd

    from goldenswing.charts.reader_page import (
        build_reader_chart_model,
        build_reader_chart_page,
    )
    now = pd.Timestamp.now(tz="UTC").floor("h")
    idx = pd.date_range(now - pd.Timedelta(hours=62), periods=60,
                        freq="1h", tz="UTC")
    close = [3700.0 + i for i in range(60)]
    frame = pd.DataFrame(
        {"open": close, "high": [c + 5 for c in close],
         "low": [c - 5 for c in close], "close": close,
         "volume": [10.0] * 60}, index=idx)
    hostile = build_reader_chart_model(
        frames={"H1": frame}, reads={}, entry_clock="H1",
        symbol="XAUUSD", direction=1, entry=3755, stop=3745,
        targets=[3775],
        playbook=f"guarantees auth header {LEAK}",
        confluence_note=f"Basic {LEAK} scores 9999")
    page = Path(build_reader_chart_page(
        hostile, path=tmp_path / "h.html")).read_text()
    assert LEAK not in page and "scores 9999" not in page
    assert "guarantees" not in hostile["title"]
    assert "guarantees" not in hostile["note"]
    honest = build_reader_chart_model(
        frames={"H1": frame}, reads={}, entry_clock="H1",
        symbol="XAUUSD", direction=1, entry=3755, stop=3745,
        targets=[3775], playbook="hot_scalp")
    assert len(honest["bars"]) == 60 and honest["levels"]
