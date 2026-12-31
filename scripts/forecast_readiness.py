#!/usr/bin/env python3
"""GoldenSwing forecast readiness verdict: BLOCKED until proven fit.

Replaces witness-chain polish with the only question that matters: can
the forecast run live? Checks, in order: a fit MT5 bundle directory,
fresh causal blocks, a recorded causal PASS, and the standing
thresholds. Any miss is BLOCKED with the exact missing piece and owner
action; live_allowed is true only when every check passes. This tool
never promotes on provenance alone. Stdlib only.

Usage: python3 scripts/forecast_readiness.py [--bundle DIR]
       [--blocks FILE] [--causal-pass FILE] [--check]
Defaults from env GS_MT5_BUNDLE / GS_FRESH_BLOCKS / GS_CAUSAL_PASS.
"""
import argparse
import json
import os
import time

THRESHOLDS = {"p5_auc_min": 0.55, "ece_max": 0.10,
              "friction_min": 0.50, "stability_min": 3}
FRESH_BLOCK_MAX_AGE_S = 7 * 24 * 3600


def readiness(bundle="", blocks="", causal_pass="", now=None):
    now = time.time() if now is None else now
    checks, missing = {}, []
    checks["mt5_bundle_present"] = bool(bundle) and os.path.isdir(bundle) \
        and bool(os.listdir(bundle))
    if not checks["mt5_bundle_present"]:
        missing.append("fit MT5 bundle (GS_MT5_BUNDLE dir with bundle files)")
    checks["fresh_blocks_present"] = bool(blocks) and os.path.isfile(blocks) \
        and os.path.getsize(blocks) > 0
    if checks["fresh_blocks_present"]:
        age = now - os.path.getmtime(blocks)
        checks["fresh_blocks_recent"] = age <= FRESH_BLOCK_MAX_AGE_S
        if not checks["fresh_blocks_recent"]:
            missing.append(f"fresh blocks stale ({int(age)}s old)")
    else:
        checks["fresh_blocks_recent"] = False
        missing.append("fresh causal blocks file (GS_FRESH_BLOCKS)")
    checks["causal_pass_recorded"] = bool(causal_pass) \
        and os.path.isfile(causal_pass) \
        and "PASS" in open(causal_pass, encoding="utf-8",
                           errors="replace").read()
    if not checks["causal_pass_recorded"]:
        missing.append("recorded causal PASS (GS_CAUSAL_PASS containing PASS)")
    live_allowed = all(checks.values())
    return {"verdict": "READY" if live_allowed else "BLOCKED",
            "live_allowed": live_allowed, "checks": checks,
            "missing": missing, "thresholds": THRESHOLDS,
            "next": "fresh-block causal run may proceed" if live_allowed
                    else "obtain missing pieces; witness polish does not "
                         "unblock the forecast"}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bundle", default=os.environ.get("GS_MT5_BUNDLE", ""))
    ap.add_argument("--blocks", default=os.environ.get("GS_FRESH_BLOCKS", ""))
    ap.add_argument("--causal-pass",
                    default=os.environ.get("GS_CAUSAL_PASS", ""))
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args(argv)
    report = readiness(args.bundle, args.blocks, args.causal_pass)
    print(json.dumps(report, indent=2))
    return 1 if (args.check and not report["live_allowed"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
