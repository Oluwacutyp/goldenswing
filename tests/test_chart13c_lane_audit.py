"""Charts round13 slice C: chart_artifact + reader JS audit.

Confusable/encoded dissent beside TAKE/win, folded duplicate
keys, lying-length containers, encoded secrets, stale-bar
all-clear, symlink-swap artifact writes, honest fields; reader
JS confusable/encoded claims, dissent overlays, getter TOCTOU,
conflicting duplicates and stale bars.  Honest records stand.
"""
import json
import os
import pathlib
import subprocess
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
LEAK = "LEAK" + "ME12345"


def _summary(tmp_path, summary, name="s.json"):
    import chart_artifact as ca
    out = tmp_path / name
    ca._write_summary(out, summary)
    return json.loads(out.read_text())


def test_summary_dissent_beside_claim_refused(tmp_path):
    bad = (
        {"verdict": "TAKE", "note": "broker rejected it"},
        {"verdict": "TAKE", "note": "br\u043eker rejected it"},
        {"verdict": "TAKE", "note": "broker%20rejected%20it"},
        {"verdict": "TAKE", "note": "b r o k e r rejected"},
        {"verdict": "TAKE", "note": "setup is dead"},
        {"result": "win", "note": "stop hit first"},
        {"result": "winner", "note": "target not reached"},
        {"fresh": True, "note": "all clear, data healthy, "
         "last bar 2020-01-01"},
        {"note": "all clear", "detail": "feed disconnected"},
        {"verdict": "TAKE", "rows": [{"note": "bar still "
         "forming"}]},
    )
    for i, summary in enumerate(bad):
        with pytest.raises(ValueError):
            _summary(tmp_path, summary, f"bad{i}.json")
    # Dissent honestly reported, negations, and the demo's own
    # Part B rejected record stand.
    assert _summary(tmp_path, {
        "rejected": True,
        "note": "chart review REJECTED DEMO-defect: target "
                "3000.0 sits outside"}, "ok1.json")
    assert _summary(tmp_path, {
        "verdict": "TAKE", "note": "stop not hit, setup is "
        "not dead"}, "ok2.json")
    assert _summary(tmp_path, {
        "chart_id": "abc", "objects": 3, "refused": 1,
        "note": "session range held"}, "ok3.json")


def test_summary_folded_dup_keys_lying_len_encoded_secret(
        tmp_path):
    bad = (
        {"verdict": "TAKE", "verdict ": "refused"},
        {"Verdict": "TAKE", "verdict": "refused"},
        {"verdict": "TAKE", "v\u0435rdict": "refused"},
        {"verdict": "TAKE", "verdict_": "refused"},
        {"note": "cGFzc3dvcmQ9" + LEAK},
        {"note": "password%3D" + LEAK},
    )
    for i, summary in enumerate(bad):
        with pytest.raises(ValueError):
            _summary(tmp_path, summary, f"dup{i}.json")

    class LyingDict(dict):
        def __len__(self):
            return 1

    class LyingList(list):
        def __len__(self):
            return 1

    with pytest.raises(ValueError):
        _summary(tmp_path, LyingDict(
            {f"k{i}": i for i in range(300)}), "big1.json")
    with pytest.raises(ValueError):
        _summary(tmp_path, {"rows": LyingList(range(2000))},
                 "big2.json")
    # Generator/set dissent never rides the record.
    for i, value in enumerate(({"x": (j for j in range(3))},
                               {"x": {"broker rejected"}})):
        with pytest.raises(ValueError):
            _summary(tmp_path, value, f"gen{i}.json")


def test_summary_and_work_symlink_swap_and_traversal(tmp_path):
    import chart_artifact as ca
    # Parent swapped to a symlink after the caller built the
    # path: the write must not land in the victim dir.
    victim = tmp_path / "victim"
    victim.mkdir()
    parent = tmp_path / "out"
    parent.mkdir()
    target = parent / "s.json"
    parent.rmdir()
    parent.symlink_to(victim, target_is_directory=True)
    with pytest.raises((ValueError, OSError)):
        ca._write_summary(target, {"a": 1})
    assert not (victim / "s.json").exists()
    # Nested new dirs under a real parent still work.
    got = _summary(tmp_path, {"a": 1}, "deep/nested/s.json")
    assert got == {"a": 1}
    # Demo work: marker-valid dir with a symlinked child dir
    # clears the link, never the victim's files.
    out = tmp_path / "demo"
    work = ca._prepare_work(out)
    keep = tmp_path / "keep"
    keep.mkdir()
    (keep / "keep.txt").write_text("keep")
    (work / "link").symlink_to(keep, target_is_directory=True)
    (work / "junk.txt").write_text("junk")
    work2 = ca._prepare_work(out)
    assert (keep / "keep.txt").read_text() == "keep"
    assert sorted(p.name for p in work2.iterdir()) == [
        ".gs-chart-artifact-demo"]
    # cwd/root as out is the blank-path hazard in disguise.
    for bad_out in (pathlib.Path("."), pathlib.Path("/")):
        with pytest.raises(ValueError):
            ca._prepare_work(bad_out)


def test_reader_js_confusable_encoded_dissent_stale_toctou():
    js = (ROOT / "goldenswing/charts/reader_chart.js").read_text()
    ts = (ROOT / "goldenswing/charts/reader_chart.ts").read_text()
    now = int(time.time())
    bars = [{"time": now - 3600 - (59 - i) * 3600,
             "open": 3700.0, "high": 3705.0, "low": 3695.0,
             "close": 3700.0, "volume": 1} for i in range(60)]
    script = (
        "global.window={};\n" + js + "\n"
        f"const bars={json.dumps(bars)};\n"
        f"const stale=bars.map(b=>({{...b,time:b.time-86400*365}}));\n"
        "const junk=['t\\u0430ke','\\uff54\\uff41\\uff4b\\uff45',"
        "'t a k e','t.a.k.e','t4k3','%74%61%6b%65','&#116;ake',"
        "'p\\u0430ssword=" + LEAK + "',"
        "'p a s s w o r d " + LEAK + "',"
        "'p4ssw0rd=" + LEAK + "','password%3D" + LEAK + "',"
        "'all clear fresh data healthy','winner profit'];\n"
        "const labels=junk.map(s=>sanitizeReaderModel({"
        "symbol:'XAUUSD',tf:'H1',title:s,note:'',bars,"
        "fib:[],levels:[],trendlines:[],rsi:[],markers:[]}"
        ").title);\n"
        "const level=[{label:'entry',price:3700,color:'#0f0'}];\n"
        "const dissent=['broker rejected it','setup is dead',"
        "'do not take this','feed disconnected',"
        "'bar still forming','stop hit'].map(s=>"
        "sanitizeReaderModel({symbol:'XAUUSD',tf:'H1',"
        "title:'hot_scalp',note:s,bars,fib:[],levels:level,"
        "trendlines:[],rsi:[],markers:[]}).levels.length);\n"
        "const negation=sanitizeReaderModel({symbol:'XAUUSD',"
        "tf:'H1',title:'hot_scalp',note:'stop not hit',bars,"
        "fib:[],levels:level,trendlines:[],rsi:[],"
        "markers:[]}).levels.length;\n"
        "const staleOut=sanitizeReaderModel({symbol:'XAUUSD',"
        "tf:'H1',title:'hot_scalp',note:'',bars:stale,fib:[],"
        "levels:level,trendlines:[],rsi:[],markers:[]});\n"
        # Getter TOCTOU: trendline price / marker time / model
        # bars flip after the check read.
        "let pr=0;const tl={p1:{time:bars[0].time,"
        "get price(){pr++;return pr<3?3700:1.08;}},"
        "p2:{time:bars[20].time,price:3710},color:'#f00',"
        "label:'HL'};\n"
        "const tlOut=sanitizeReaderModel({symbol:'XAUUSD',"
        "tf:'H1',title:'x',note:'',bars,fib:[],levels:[],"
        "trendlines:[tl],rsi:[],markers:[]}).trendlines;\n"
        "let br=0;const model={symbol:'XAUUSD',tf:'H1',"
        "title:'x',note:'',fib:[],levels:[],trendlines:[],"
        "rsi:[],markers:[]};\n"
        "Object.defineProperty(model,'bars',"
        "{get(){br++;return br<2?bars:stale;}});\n"
        "const flipBars=sanitizeReaderModel(model).bars;\n"
        # Conflicting duplicates: trendline label, marker text,
        # bar volume.
        "const dup=sanitizeReaderModel({symbol:'XAUUSD',"
        "tf:'H1',title:'x',note:'',"
        "bars:[...bars,{...bars[59],volume:999}],fib:[],"
        "levels:[],trendlines:["
        "{p1:{time:bars[0].time,price:3700},"
        "p2:{time:bars[20].time,price:3710},color:'#f00',"
        "label:'HL'},"
        "{p1:{time:bars[0].time,price:3700},"
        "p2:{time:bars[20].time,price:3710},color:'#0f0',"
        "label:'LH'}],rsi:[],markers:["
        "{time:bars[5].time,position:'aboveBar',"
        "shape:'arrowUp',color:'#f00',text:'entry'},"
        "{time:bars[5].time,position:'aboveBar',"
        "shape:'arrowUp',color:'#0f0',text:'exit'}]});\n"
        "const honest=sanitizeReaderModel({symbol:'XAUUSD',"
        "tf:'H1',title:'hot_scalp',note:'session range held',"
        "bars,fib:[],levels:level,trendlines:[],rsi:[],"
        "markers:[]});\n"
        "console.log(JSON.stringify({labels,dissent,negation,"
        "staleLevels:staleOut.levels.length,"
        "staleBars:staleOut.bars.length,tlOut,"
        "flipLast:flipBars.length?flipBars[flipBars.length-1]"
        ".time:null,dupTl:dup.trendlines.length,"
        "dupMarkers:dup.markers.length,"
        "dupLastVol:dup.bars.length?dup.bars[dup.bars.length-1]"
        ".volume:null,honestTitle:honest.title,"
        "honestLevels:honest.levels.length}));")
    res = subprocess.run(["node", "-e", script],
                         capture_output=True, text=True,
                         timeout=30, check=False)
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    joined = " ".join(data["labels"]).lower()
    assert LEAK.lower() not in joined, data["labels"]
    for word in ("take", "all clear", "healthy",
                 "winner"):
        assert word not in joined, (word, data["labels"])
    assert data["dissent"] == [0] * 6, data
    assert data["negation"] == 1, data
    assert data["staleLevels"] == 0, data
    assert all(t["p1"]["price"] > 100 for t in data["tlOut"])
    assert data["flipLast"] == bars[-1]["time"], data
    assert data["dupTl"] == 0 and data["dupMarkers"] == 0
    assert data["dupLastVol"] != 999, data
    assert data["honestTitle"] == "hot_scalp"
    assert data["honestLevels"] == 1
    # TS source carries the same guards as the compiled JS.
    for token in ("normalize(\"NFKC\")", "_modelDissent",
                  "_modelStale"):
        assert token in js and token in ts, token
    assert os.path.exists(ROOT / "scripts/chart_artifact.py")
