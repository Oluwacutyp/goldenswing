#!/usr/bin/env python3
"""GoldenSwing bundle-or-park readiness: BLOCKED until gate earns PASS.

Broken before: any non-empty dir + any fresh file + any file containing
the substring PASS (including "NOT PASS") returned READY with
live_allowed=true, and standing thresholds were never measured.
Readiness is not fit and not a gate verdict (see
scripts/fit_bundle_readiness.py, which re-earns fit from bundle bytes);
only the fresh gate itself can ever set live_allowed. This operator
therefore always reports verdict BLOCKED / live_allowed=false and
answers the operator question: bundle, park, or undecided?

States: PARKED (explicit park, reason + future review date),
BUNDLE_OWED (bundle chosen/pieces supplied, strict pieces missing),
READY_FOR_GATE (all strict pieces present, still BLOCKED),
UNDECIDED_BLOCKED (no decision recorded).

Strict pieces: bundle real non-symlink dir with strict JSON
manifest.json object; blocks strict JSON >=1 block record, mtime
neither stale (>7d) nor future-dated; causal strict JSON
{"status":"PASS","causal":true} (substring earns nothing); measured
thresholds must meet 0.55<=p5 AUC<=1, 0<=ECE<=0.10,
0.50<friction<=1, stability>=3, null/missing/impossible fails;
now must be finite epoch seconds in datetime range, hostile
now earns no recency or park. Stdlib only, no network.

Usage: forecast_readiness.py [--decision bundle|park]
 [--park-reason TEXT --review-date YYYY-MM-DD] [--bundle DIR]
 [--blocks FILE] [--causal-pass FILE] [--measured FILE] [--check]
Env: GS_DECISION GS_MT5_BUNDLE GS_FRESH_BLOCKS GS_CAUSAL_PASS GS_MEASURED.
--check exits 1 while BLOCKED (until gate, not this tool, earns live).
"""
import argparse, contextlib, datetime, io, json, math, os, sys, time

THRESHOLDS = {"p5_auc_min": 0.55, "ece_max": 0.10,
              "friction_min": 0.50, "stability_min": 3}
FRESH_BLOCK_MAX_AGE_S = 7 * 24 * 3600
FUTURE_SKEW_S = 300

def _no_lone_surrogates(value):
    """Refuse lone-surrogate strings anywhere in a strict
    JSON value: a "\\ud800" escape parses in Python but
    crashes every UTF-8 consumer downstream and re-emits
    as JSON text no strict parser reads the same.  A
    valid surrogate pair already combined into one code
    point at parse time and stays accepted."""
    stack = [value]
    while stack:
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(ch) <= 0xDFFF
                   for ch in node):
                raise ValueError(
                    "lone surrogate in strict JSON")
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    return value


def _strict_json_file(path):
    if not path or os.path.islink(path) or not os.path.isfile(path):
        raise ValueError("missing or aliased")
    if os.stat(path).st_nlink != 1:
        raise ValueError("hardlink alias")
    def _no_dupes(pairs):
        doc = {}
        for k, v in pairs:
            if k in doc: raise ValueError(f"duplicate key {k!r}")
            doc[k] = v
        return doc
    def _no_const(name): raise ValueError(f"non-finite {name}")
    def _bounded_float(token):
        # 1e999 mints inf without spelling Infinity.
        value = float(token)
        if value - value != 0:
            raise ValueError("non-finite JSON number")
        return value

    def _bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("JSON integer too large")
        return int(token)
    try:
        with open(path, encoding="utf-8") as fh:
            return _no_lone_surrogates(json.load(fh, object_pairs_hook=_no_dupes,
                             parse_constant=_no_const,
                             parse_float=_bounded_float,
                             parse_int=_bounded_int))
    except RecursionError:
        # Hostile nesting is unreadable evidence, a named
        # missing piece -- never a crash with no verdict.
        raise ValueError("nested too deeply") from None

def _num(v):
    if type(v) not in (int, float): return False
    try: return math.isfinite(v)
    except OverflowError: return False

# Datetime-representable epoch range; hostile now outside it
# (inf/NaN/str/bool/huge) crashed age/park maths with no
# verdict, and bool now parked at the epoch.
NOW_MIN, NOW_MAX = -62135596800, 253402300799

def _now_ok(now):
    return _num(now) and NOW_MIN <= now <= NOW_MAX

def _bundle_ok(bundle):
    if not bundle or os.path.islink(bundle) or not os.path.isdir(bundle):
        return False
    try: doc = _strict_json_file(os.path.join(bundle, "manifest.json"))
    except (ValueError, OSError): return False
    return type(doc) is dict and bool(doc)

def _blocks_ok(blocks, now):
    try: doc = _strict_json_file(blocks)
    except (ValueError, OSError): return False, False
    records = doc.get("blocks") if type(doc) is dict else doc
    present = type(records) is list and len(records) >= 1 \
        and all(type(r) is dict and bool(r) for r in records)
    if not present: return False, False
    if not _now_ok(now): return True, False
    age = now - os.path.getmtime(blocks)
    return True, -FUTURE_SKEW_S <= age <= FRESH_BLOCK_MAX_AGE_S

def _causal_ok(causal_pass):
    try: doc = _strict_json_file(causal_pass)
    except (ValueError, OSError): return False
    return type(doc) is dict and doc.get("status") == "PASS" \
        and doc.get("causal") is True

def _measured_ok(measured):
    if measured is None: return None
    if type(measured) is str:
        try: measured = _strict_json_file(measured)
        except (ValueError, OSError): return False
    if type(measured) is not dict: return False
    auc, ece = measured.get("p5_auc"), measured.get("ece")
    fric, stab = measured.get("friction"), measured.get("stability")
    return _num(auc) and THRESHOLDS["p5_auc_min"] <= auc <= 1 \
        and _num(ece) and 0 <= ece <= THRESHOLDS["ece_max"] \
        and _num(fric) and THRESHOLDS["friction_min"] < fric <= 1 \
        and type(stab) is int and stab >= THRESHOLDS["stability_min"]

def readiness(bundle="", blocks="", causal_pass="", now=None,
              decision="", park_reason="", review_date="",
              measured=None):
    now = time.time() if now is None else now
    decision = str(decision or "").strip().lower()
    checks, missing = {}, []
    checks["now_valid"] = _now_ok(now)
    if not checks["now_valid"]:
        missing.append("valid now timestamp (finite epoch seconds; "
                       "hostile now earns no recency or park)")
    checks["mt5_bundle_manifest"] = _bundle_ok(bundle)
    if not checks["mt5_bundle_manifest"]:
        missing.append("fit MT5 bundle dir with strict manifest.json "
                       "(GS_MT5_BUNDLE; fit re-earned by "
                       "fit_bundle_readiness, never manifest claim)")
    present, recent = _blocks_ok(blocks, now)
    checks["fresh_blocks_present"] = present
    checks["fresh_blocks_recent"] = recent
    if not present:
        missing.append("fresh causal blocks strict JSON >=1 block "
                       "record (GS_FRESH_BLOCKS)")
    elif not recent:
        missing.append("fresh blocks stale or future-dated (>7d/skew)")
    checks["causal_pass_recorded"] = _causal_ok(causal_pass)
    if not checks["causal_pass_recorded"]:
        missing.append('recorded causal PASS strict JSON '
                       '{"status":"PASS","causal":true} '
                       "(GS_CAUSAL_PASS; substring earns nothing)")
    m_ok = _measured_ok(measured)
    checks["thresholds_measured_pass"] = bool(m_ok)
    if m_ok is None:
        missing.append("measured thresholds (p5 AUC/ECE/friction/"
                       "stability; null is not a pass)")
    elif not m_ok:
        missing.append("measured thresholds fail standing gates "
                       "(p5>=0.55, ECE<=0.10, friction>0.50, "
                       "stability>=3)")
    park_valid = False
    if decision == "park" and checks["now_valid"]:
        try:
            review = datetime.date.fromisoformat(str(review_date))
            today = datetime.datetime.fromtimestamp(
                now, datetime.timezone.utc).date()
            park_valid = bool(str(park_reason).strip()) \
                and review > today
        except (ValueError, OverflowError, OSError):
            park_valid = False
    if decision == "park":
        if not park_valid:
            missing.append("park decision needs a reason and a future "
                           "--review-date YYYY-MM-DD")
    elif decision not in ("", "bundle"):
        missing.append(f"unknown decision {decision!r}; choose bundle or park")
    if decision == "park" and park_valid:
        state = "PARKED"
        nxt = (f"parked until review {review_date}: {park_reason}; "
               "forecast BLOCKED, no witness successor earns live")
    elif not missing:
        state = "READY_FOR_GATE"
        nxt = ("run the fresh gate on these pieces; readiness "
               "promotes nothing, gate alone earns live_allowed")
    elif decision == "bundle" or bundle or blocks or causal_pass:
        state = "BUNDLE_OWED"
        nxt = "obtain missing pieces; witness polish does not unblock"
    else:
        state = "UNDECIDED_BLOCKED"
        nxt = ("operator decision owed: supply the fit MT5 bundle "
               "path or park with reason + review date")
    return {"verdict": "BLOCKED", "state": state,
            "live_allowed": False, "promotion_authorized": False,
            "decision": decision or None, "checks": checks,
            "missing": missing, "thresholds": THRESHOLDS, "next": nxt}

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--decision", default=os.environ.get("GS_DECISION", ""))
    ap.add_argument("--park-reason", default="")
    ap.add_argument("--review-date", default="")
    ap.add_argument("--bundle", default=os.environ.get("GS_MT5_BUNDLE", ""))
    ap.add_argument("--blocks", default=os.environ.get("GS_FRESH_BLOCKS", ""))
    ap.add_argument("--causal-pass", default=os.environ.get("GS_CAUSAL_PASS", ""))
    ap.add_argument("--measured", default=os.environ.get("GS_MEASURED") or None)
    ap.add_argument("--check", action="store_true")
    # Exact argv snapshot + help sole door (hostile21):
    # non-list argv crashed list(), --help swallowed junk.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("usage error -- refusing", file=sys.stderr)
            return 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("usage error -- refusing", file=sys.stderr)
        return 2
    flags = ("--decision", "--park-reason", "--review-date",
             "--bundle", "--blocks", "--causal-pass",
             "--measured", "--check")
    seen = set()
    for tok in toks:
        if tok == "--":
            break
        if type(tok) is not str:
            print("usage error -- refusing", file=sys.stderr)
            return 2
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                # Argparse last-wins silently replaced the
                # first stated decision/path; refuse.
                print(f"duplicate flag {name} -- refusing",
                      file=sys.stderr)
                return 2
            seen.add(name)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            a = ap.parse_args(toks)
    except SystemExit as exc:
        if exc.code == 0:
            raise
        # Never echo an unknown/secret-shaped token.
        print("usage error -- refusing", file=sys.stderr)
        return 2
    report = readiness(a.bundle, a.blocks, a.causal_pass,
                       decision=a.decision, park_reason=a.park_reason,
                       review_date=a.review_date, measured=a.measured)
    print(json.dumps(report, indent=2))
    return 1 if (a.check and not report["live_allowed"]) else 0

if __name__ == "__main__":
    raise SystemExit(main())
